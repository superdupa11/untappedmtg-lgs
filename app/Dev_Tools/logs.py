import logging
import platform
from datetime import date
from termcolor import colored
from os import system
import configparser
import json


class Logging:
    def __init__(self):
        self.date = date.today()
        self.log_levels = {"debug": logging.DEBUG, "info": logging.INFO, "error": logging.ERROR}
        self.get_current_config()
        if platform.system() == 'Windows':
            system('color')
        
    def load_config_file(self, section):
        config = configparser.ConfigParser(interpolation=None)
        config.read('./app/App_Files/Config/config.ini')
        preset_options = {}
        for item in config.items(section):
            preset_options[item[0]] = json.loads(config.get(section, item[0]))
        return preset_options    
    
    def get_current_config(self):
        self.log_file = f"./app/App_Files/Logs/{self.date}.txt"
        self.logging_level = self.log_levels[self.load_config_file('Server-Info')['log_level']]
        self.config = logging.basicConfig(level=self.logging_level, filename=self.log_file,format="%(asctime)s - %(levelname)s: %(message)s",filemode='a')
        
    def debug(self, message):
        self.get_current_config()
        if self.logging_level <= 10:
            print(f"[{colored('DEBUG', 'yellow')}] - {message}")
            logging.debug(message)
        
    def info(self, message):
        self.get_current_config()
        if self.logging_level <=20:
            print(f"[{colored('INFO', 'green')}] - {message}")
            logging.info(message)

    def error(self, message):
        self.get_current_config()
        if self.logging_level <= 40:
            print(f"[{colored('ERROR', 'red')}] - {message}")
            logging.error(message)
