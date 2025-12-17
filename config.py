"""
Configuration Management for TMH PLC Gateway
Loads settings from .env file to avoid hardcoding values in code
"""
import os
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

class Config:
    """
    Configuration class that reads from environment variables
    with sensible defaults if not set
    """

    # Flask Server Configuration
    FLASK_HOST = os.getenv('FLASK_HOST', '0.0.0.0')
    FLASK_PORT = int(os.getenv('FLASK_PORT', 5000))
    FLASK_DEBUG = os.getenv('FLASK_DEBUG', 'False').lower() == 'true'

    # SCADA Configuration
    SCADA_HOST = os.getenv('SCADA_HOST', '192.168.20.50')
    SCADA_PORT = int(os.getenv('SCADA_PORT', 5000))
    SCADA_TIMEOUT = int(os.getenv('SCADA_TIMEOUT', 5))

    # PLC Configuration
    PLC_CHANNEL = int(os.getenv('PLC_CHANNEL', 12))
    PLC_TIMEOUT = int(os.getenv('PLC_TIMEOUT', 100))
    PLC_POLL_INTERVAL = int(os.getenv('PLC_POLL_INTERVAL', 5))

    # Database Configuration
    DATABASE_URI = os.getenv('DATABASE_URI', 'sqlite:///pick_req.db')

    # Logging Configuration
    LOG_LEVEL = os.getenv('LOG_LEVEL', 'INFO')
    LOG_DIR = os.getenv('LOG_DIR', './logs')
    LOG_MAX_BYTES = int(os.getenv('LOG_MAX_BYTES', 10485760))  # 10MB default
    LOG_BACKUP_COUNT = int(os.getenv('LOG_BACKUP_COUNT', 5))

    @classmethod
    def display_config(cls):
        """Display current configuration (useful for debugging)"""
        print("=" * 50)
        print("TMH PLC Gateway Configuration")
        print("=" * 50)
        print(f"Flask Host: {cls.FLASK_HOST}")
        print(f"Flask Port: {cls.FLASK_PORT}")
        print(f"Flask Debug: {cls.FLASK_DEBUG}")
        print(f"SCADA Host: {cls.SCADA_HOST}")
        print(f"SCADA Port: {cls.SCADA_PORT}")
        print(f"PLC Channel: {cls.PLC_CHANNEL}")
        print(f"PLC Timeout: {cls.PLC_TIMEOUT}ms")
        print(f"Poll Interval: {cls.PLC_POLL_INTERVAL}s")
        print(f"Database: {cls.DATABASE_URI}")
        print(f"Log Level: {cls.LOG_LEVEL}")
        print("=" * 50)
