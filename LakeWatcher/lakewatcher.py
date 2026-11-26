#! /usr/bin/python3

import requests
import urllib.request
import inspect
from datetime import datetime
from paho.mqtt import publish as publish
import json
import syslog
import os
import schedule
import time

USGS_IV_URL = 'https://waterservices.usgs.gov/nwis/iv/'
USGS_SITE = '02168500'
# USGS method IDs distinguishing the time series at the site
water_depth_method = 177214         # 00062 reservoir elevation, ft
water_temp_top_method = 177216      # 00010 water temp TOP, deg C
water_temp_bottom_method = 177218   # 00010 water temp BOTTOM, deg C
CFG_PATH = '/etc/default/weatherwatcher/config.json'
host = ''
token = ''

def read_config() -> None:
    """Reads configuration from a JSON file to get the host and token."""
    global host, token
    if os.path.exists(CFG_PATH):
        with open(CFG_PATH) as json_file:
            cfg = json.load(json_file)
            print(cfg)
            if 'THINGSBOARD_HOST' in cfg:
                host = cfg['THINGSBOARD_HOST']
            if 'ACCESS_TOKEN' in cfg:
                token = cfg['ACCESS_TOKEN']

def ctof(temp: float) -> float:
    """Converts Celsius to Fahrenheit."""
    try:
        return (float(temp) * 9/5) + 32
    except (TypeError, ValueError):
        return 0.0

def fetch_lake_data() -> dict | None:
    """Fetches the latest instantaneous values from the USGS Water Services IV API.

    Series with no recent reading are reported as 0.0 to mark them invalid.
    """
    params = {'format': 'json', 'sites': USGS_SITE, 'parameterCd': '00010,00062',
              'period': 'P1D', 'siteStatus': 'all'}
    try:
        response = requests.get(USGS_IV_URL, params=params, timeout=30)
    except requests.RequestException as e:
        syslog.syslog(syslog.LOG_ERR, f"{inspect.currentframe().f_code.co_name} request failed: {type(e).__name__}")
        return None
    print(response.status_code)
    if response.status_code != 200:
        syslog.syslog(syslog.LOG_ERR, f"{inspect.currentframe().f_code.co_name} received {response.status_code}:{response.reason}")
        return None

    # Latest value per method ID, skipping the series' no-data sentinel
    latest = {}
    for series in response.json()['value']['timeSeries']:
        no_data = series['variable']['noDataValue']
        for block in series['values']:
            readings = [v for v in block['value'] if float(v['value']) != no_data]
            if block['method'] and readings:
                latest[block['method'][0]['methodID']] = float(readings[-1]['value'])

    if not latest:
        syslog.syslog(syslog.LOG_ERR, f"{inspect.currentframe().f_code.co_name} found no recent values")
        return None
    water_depth = latest.get(water_depth_method, 0.0)
    water_temp_top = ctof(latest[water_temp_top_method]) if water_temp_top_method in latest else 0.0
    water_temp_bottom = ctof(latest[water_temp_bottom_method]) if water_temp_bottom_method in latest else 0.0
    lake_data_json = {'temp_top': water_temp_top, 'temp_bottom': water_temp_bottom, 'water_level': water_depth}
    return lake_data_json


def fetch_weather(lat: str, long: str, key: str) -> dict | None:
    """Fetches weather data from the OpenWeatherMap API."""
    print(f'Fetching forecast for lat {lat} long {long}')  # Press Ctrl+F8 to toggle the breakpoint.
    r = requests.get(f"https://api.openweathermap.org/data/2.5/weather?lat={lat}&lon={long}&appid={key}&units=imperial")
    print(r.status_code)
    print(r.text)
    if r.status_code != 200:
        print(f"Error {r.status_code} fetching weather")
        return None
    else:
        data = json.loads(r.text)
        weather_data = {'temp': data["main"]["temp"], 'pressure': data["main"]["pressure"],
                        'humidity': data["main"]["humidity"], 'windspeed': data["wind"]["speed"],
                        'winddeg': data["wind"]["deg"]}
        return weather_data


def publish_data(source: str, data: dict | None):
    if data is not None:
        try:
            publish.single('v1/devices/me/telemetry', json.dumps(data), hostname=host,
                           auth={'username': token, 'password': ''})
            print(f"[{datetime.now()}] Successfully published {source} data: {data}")
        except ConnectionRefusedError:
            syslog.syslog(syslog.LOG_ERR, f"{source} received ConnectionRefusedError")
        except Exception as e:
            syslog.syslog(syslog.LOG_ERR,
                          f"{source} received unexpected Exception {type(e).__name__}")
    else:
        syslog.syslog(syslog.LOG_ERR, f"{source} received None data")

def lake_data_job() -> None:
    """Job that fetches data and publishes it to ThingsBoard."""
    data = fetch_lake_data()
    publish_data(source='LakeWatcher', data= data)



def weather_data_job() -> None:
    """Job that fetches weather data and publishes it to ThingsBoard."""
    data = fetch_weather(lat="34.034914", long="-81.271652", key="e2a03fbc86a197fedee6c8777c2cf149")
    publish_data(source='WeatherWatcher', data= data)

if __name__ == '__main__':
    read_config()
    syslog.openlog(logoption=syslog.LOG_PID, facility=syslog.LOG_DAEMON)
    
    print("Starting LakeWatcher...")
    
    # Run once immediately
    lake_data_job()
    weather_data_job()
    
    # Schedule to run every 6 hours (4 times a day)
    schedule.every(6).hours.do(lake_data_job)
    
    # Schedule to run every 15 minutes
    schedule.every(15).minutes.do(weather_data_job)
    
    while True:
        schedule.run_pending()
        time.sleep(60)
