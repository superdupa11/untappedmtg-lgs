import json
import os
import configparser

def load_config(section):
    """A config.ini section, with SECTION_KEY env vars (e.g. SQL_INFO_BACKEND) overriding it, the
    same way the app's API.handlers.config does. A missing section is empty."""
    config = configparser.ConfigParser(interpolation=None)
    config.read('./app/App_Files/Config/config.ini')
    config_options = {}
    if config.has_section(section):
        for item in config.items(section):
            config_options[item[0]] = json.loads(config.get(section, item[0]))
    prefix = f"{section.upper().replace('-', '_')}_"
    for env_name, env_value in os.environ.items():
        if env_name.startswith(prefix):
            try:
                config_options[env_name[len(prefix):].lower()] = json.loads(env_value)
            except json.JSONDecodeError:
                config_options[env_name[len(prefix):].lower()] = env_value
    return config_options
