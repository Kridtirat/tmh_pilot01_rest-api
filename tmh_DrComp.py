import requests
import json
import time
from datetime import datetime
import sys
import signal
from functools import wraps
import logging
from logging.handlers import RotatingFileHandler
import os

# Import configuration
from config import Config

# Platform-aware PLC driver loading
# Use mock driver on Windows for development, real driver on Linux for production
import platform

if platform.system() == 'Windows':
    # Running on Windows - use mock PLC driver for testing
    from mock_plc_driver import *
    print("=" * 60)
    print("⚠️  DEVELOPMENT MODE: Using MOCK PLC driver (Windows)")
    print("=" * 60)
else:
    # Running on Linux - use real CITL library
    try:
        from CITL_LinuxPy import *
        print("=" * 60)
        print("✅ PRODUCTION MODE: Using REAL PLC driver (Linux)")
        print("=" * 60)
    except ImportError as e:
        print("=" * 60)
        print("❌ ERROR: CITL_LinuxPy library not found!")
        print("Please copy CITL_LinuxPy.so to project directory")
        print("=" * 60)
        sys.exit(1)

#######################################################################################
# LOGGING SETUP
#######################################################################################

def setup_logging(log_name='tmh_polling'):
    """
    Setup structured logging with rotating file handler

    BENEFITS:
    - Automatic log rotation prevents disk space issues
    - Timestamps on every message for debugging
    - Both file and console output
    - Configurable log levels (DEBUG, INFO, WARNING, ERROR)

    Args:
        log_name: Name for the logger (default: 'tmh_polling')

    Returns:
        Configured logger instance
    """
    # Create logs directory if it doesn't exist
    os.makedirs(Config.LOG_DIR, exist_ok=True)

    # Create logger
    logger = logging.getLogger(log_name)
    logger.setLevel(getattr(logging, Config.LOG_LEVEL))

    # Remove any existing handlers to avoid duplicates
    logger.handlers.clear()

    # Create rotating file handler
    log_file = os.path.join(Config.LOG_DIR, f"{log_name}.log")
    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=Config.LOG_MAX_BYTES,  # 10 MB default
        backupCount=Config.LOG_BACKUP_COUNT  # Keep 5 backup files
    )

    # Create console handler
    # Configure with UTF-8 encoding for emoji support on Windows
    console_handler = logging.StreamHandler(sys.stdout)
    if hasattr(console_handler.stream, 'reconfigure'):
        try:
            # Python 3.7+: Reconfigure stdout to use UTF-8
            console_handler.stream.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass  # If reconfigure fails, use default encoding

    # Create formatter
    formatter = logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )

    # Set UTF-8 encoding for file handler as well
    file_handler.setFormatter(formatter)
    if hasattr(file_handler, 'stream'):
        try:
            file_handler.stream.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass

    console_handler.setFormatter(formatter)

    # Add handlers to logger
    logger.addHandler(file_handler)
    logger.addHandler(console_handler)

    return logger

# Initialize logger for PLC polling daemon
logger = setup_logging('tmh_polling')

#######################################################################################
# RETRY LOGIC DECORATOR
#######################################################################################

def retry_on_failure(max_attempts=3, delay=1.0, backoff=2.0):
    """
    Decorator for retrying failed operations with exponential backoff

    Automatically retries SCADA callbacks if network fails temporarily.
    """
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            attempts = 0
            current_delay = delay

            while attempts < max_attempts:
                try:
                    return func(*args, **kwargs)
                except Exception as e:
                    attempts += 1
                    if attempts >= max_attempts:
                        logger.error(f"❌ {func.__name__} failed after {max_attempts} attempts: {e}")
                        raise

                    logger.warning(f"⚠️  {func.__name__} failed (attempt {attempts}/{max_attempts}), retrying in {current_delay}s...")
                    time.sleep(current_delay)
                    current_delay *= backoff

            return None
        return wrapper
    return decorator

#######################################################################################
# HELPER FUNCTIONS FOR DATA DECODING
#######################################################################################

def decode_mission_id(data_words, strip_nulls=False):
    """
    Decode mission ID from PLC word data

    OPTIMIZATION: Eliminates code duplication between Pick and Drop handlers.
    Converts PLC word format back to string.

    Args:
        data_words: List of 16-bit words from PLC (e.g., D5065-D5067)
        strip_nulls: If True, removes null bytes (\\x00) from result

    Returns:
        Decoded mission ID string

    Example:
        data_words = [0x4241, 0x3143, 0x3332]  # "AB", "C1", "23"
        decode_mission_id(data_words) → "ABC123"
    """
    result = []

    for num in data_words:
        # Extract 2 characters from each 16-bit word
        # Lower byte (bits 0-7)
        w1 = num & 0x00ff
        # Upper byte (bits 8-15)
        w2 = (num & 0xff00) >> 8

        # Convert ASCII values to characters
        result.append(chr(w1))
        result.append(chr(w2))

    mission_id = ''.join(result)

    # Remove null bytes if requested (used for Drop operations)
    if strip_nulls:
        mission_id = mission_id.replace('\x00', '')

    return mission_id

######PLC MAIN START OPERATION SECTION#######
def run_plc():

    
    lPath = []
    # Init MDR Function
    mdrAppInit()
    # Communication Channel Open
    sCommCh = Config.PLC_CHANNEL
    lCommTimeout = Config.PLC_TIMEOUT
    sRet = mdrOpen(sCommCh, -1, lPath, lCommTimeout)

    if sRet != 0:
        logger.error(f"mdrOpen failed with error code: {sRet}")
        return -1

    logger.info(f"✅ PLC connection opened successfully: Channel {sCommCh}, Path {lPath[0]}")
    

    while True :
        try:

            PLC_Read_data(sRet,lPath)
            time.sleep(Config.PLC_POLL_INTERVAL)

        except IndexError as e:
            logger.error(f"Index error in PLC read operation: {e}")

        except KeyboardInterrupt:
            # Close Channel
            logger.info("🛑 Received keyboard interrupt, closing PLC connection...")
            sRet = mdrClose(lPath[0])
            if sRet != 0:
                logger.error(f"mdrClose failed with error code: {sRet}")
                return -1
            logger.info("✅ PLC connection closed successfully")
            return 0

######PLC READ PLC SECTION#######
def PLC_Read_data(sRet,lPath):


#### Read Bit :  M5001 Pick_AGV_Recev,M5100 Drop_AGV_Req 2 block #####
    Read_MDev = [2,4,5001,1,4,5100,1]
    Read_bitM = [] # Receive M 16bit in decimal data
    MBufSize = 4 # (2block x 2)
    sRet = mdrRandR(lPath[0], 4, 0, 0, 0, 0, Read_MDev, Read_bitM, MBufSize) #Command receive data from PLC
    logger.debug(f"📊 M-bits read: {Read_bitM}")


####  READ WORD : D5065-D5067 MISSION_ID ####
    lSize_D5065 = [6] # lSize = totaldata x 2
    Read_D5065 = []
    sRet = mdrReceive(lPath[0], 4, 0, 0, 0, 0, 13, 5065, lSize_D5065, Read_D5065) #Command receive data from PLC
    logger.debug(f"📊 D5065 read: {Read_D5065}")
####  READ WORD : D5115-D5117 MISSION_ID ####
    lSize_D5115 = [6] # lSize = totaldata x 2
    Read_D5115 = []
    sRet = mdrReceive(lPath[0], 4, 0, 0, 0, 0, 13, 5115, lSize_D5115, Read_D5115) #Command receive data from PLC
    logger.debug(f"📊 D5115 read: {Read_D5115}")
####  READ WORD : D5120-D5121 MISSION_ID ####
    lSize_D5120 = [4] # lSize = totaldata x 2
    Read_D5120 = []
    sRet = mdrReceive(lPath[0], 4, 0, 0, 0, 0, 13, 5120, lSize_D5120, Read_D5120) #Command receive data from PLC
    logger.debug(f"📊 D5120 read: {Read_D5120}")

    
####  CHECK Bit : #M5001 Pick_AGV_Recev ####
    if Read_bitM[0] == 1:
        logger.info("🚩 M5001 triggered: AGV pick request completed")
        storage_item_code = Read_D5065
        logger.debug(f"D5065 data (M5001): {storage_item_code}")

        # OPTIMIZATION: Use helper function to decode mission ID
        mission_id = decode_mission_id(storage_item_code, strip_nulls=False)
        logger.info(f"📤 Decoded Mission ID: {mission_id}")
        logger.info("Sending pick completion response to SCADA...")

        Bastain_Pick_Resp(mission_id)

####  CHECK Bit : #M5100 Drop_AGV_Req  ####
    if Read_bitM[1] == 1:  # M5100
        logger.info("🚩 M5100 triggered: AGV drop completed")
        #DropCompleted MISSION_ID and MISSION_STATUS
        drop_ms_id = Read_D5115
        logger.debug(f"D5115 data (M5100): {drop_ms_id}")

        drop_ms_status = Read_D5120
        logger.debug(f"D5120 data (M5100): {drop_ms_status}")

        # OPTIMIZATION: Use helper function to decode mission ID
        mission_id = decode_mission_id(drop_ms_id, strip_nulls=True)
        logger.info(f"📤 Decoded Mission ID (nulls stripped): {mission_id}")
        # OPTIMIZATION: Use helper function to decode mission Status
        mission_status = decode_mission_id(drop_ms_status, strip_nulls=True)
        logger.info(f"📤 Decoded Mission ID (nulls stripped): {mission_status}")

        # Extract additional data from mission ID if needed
        # Example: If mission ID contains status codes at specific positions
        if len(mission_id) >= 12:
            pen_item = mission_id[10:11]
            mouse_item = mission_id[11:]
            logger.debug(f"BASKET items - Pen: {pen_item}, Mouse: {mouse_item}")

        
        #if len(mission_status) >= 6:
        #    pen_item = mission_status[10:11]
        #    mouse_item = mission_status[11:]
        #    logger.debug(f"BASKET items - Pen: {pen_item}, Mouse: {mouse_item}")
        # For now, using "0" as default
        logger.info("Sending drop completion response to SCADA...")
        Bastain_Drop_Resp(mission_id, mission_status)

    if sRet != 0: #Check when error send error code
        logger.error(f"mdrReceive failed with error code: {sRet}")
        return -1  
        
      



##########AGC PickRequest Complete Sent Response to Bastain#############
@retry_on_failure(max_attempts=3, delay=1.0, backoff=2.0)
def Bastain_Pick_Resp(mission_id):
    """
    Send pick completion notification to SCADA

    RELIABILITY: Automatically retries up to 3 times if SCADA is unreachable.
    Retry delays: 1s, 2s, 4s (exponential backoff)
    """
    # Server URL (from configuration)
    url = f"http://{Config.SCADA_HOST}:{Config.SCADA_PORT}/exactaApi/PickCompleted"

    # Example payload (you can change values dynamically)
    payload = {
        "DATE_STAMP": datetime.now().strftime("%Y%m%d%H%M%S"),  # auto-generate timestamp
        "MISSION_RESPONSE": "9001",
        "MISSION_ID": mission_id,
        "MISSION_STATUS": "0"
        }
        #MISSION_RESPONSE: 9001 -> AGV Receive completed
        #MISSION_STATUS : 0 ->  MISSION_Incompleted
    # Send POST request
    try:
        response = requests.post(url, json=payload, timeout=Config.SCADA_TIMEOUT)

        # Check response
        if response.status_code == 200 or response.status_code == 201:
            logger.info(f"✅ Pick completion sent to SCADA successfully")
            logger.debug(f"SCADA response: {response.json()}")
        else:
            logger.warning(f"⚠️ SCADA returned error {response.status_code}: {response.text}")

    except requests.exceptions.RequestException as e:
        logger.error(f"❌ Pick completion request to SCADA failed: {str(e)}")
        raise  # Re-raise for retry decorator to handle

##########AGC DropCompleted Sent Request to Bastain#############
@retry_on_failure(max_attempts=3, delay=1.0, backoff=2.0)
def Bastain_Drop_Resp(mission_id, mission_status):
    """
    Send drop completion notification to SCADA

    RELIABILITY: Automatically retries up to 3 times if SCADA is unreachable.
    Retry delays: 1s, 2s, 4s (exponential backoff)
    """
    # Server URL (from configuration)
    url = f"http://{Config.SCADA_HOST}:{Config.SCADA_PORT}/exactaApi/DropCompleted"

    # Example payload (you can change values dynamically)
    payload = {
        "DATE_STAMP": datetime.now().strftime("%Y%m%d%H%M%S"),  # auto-generate timestamp
        "MISSION_RESPONSE": "0",
        "MISSION_ID": mission_id,
        "MISSION_STATUS": mission_status
        }
        #MISSION_RESPONSE: 0 -> AGV DropCompleted/MISSION Completed
        #MISSION_STATUS :  100:MISSION_Success,101:MISSION_Failed,102:MISSION_Exception

    # Send POST request
    try:
        response = requests.post(url, json=payload, timeout=Config.SCADA_TIMEOUT)

        # Check response
        if response.status_code == 200 or response.status_code == 201:
            logger.info(f"✅ Drop completion sent to SCADA successfully")
            logger.debug(f"SCADA response: {response.json()}")
        else:
            logger.warning(f"⚠️ SCADA returned error {response.status_code}: {response.text}")

    except requests.exceptions.RequestException as e:
        logger.error(f"❌ Drop completion request to SCADA failed: {str(e)}")
        raise  # Re-raise for retry decorator to handle




# -------------------
# Graceful Shutdown Handler
# -------------------
def signal_handler(sig, frame):
    """
    Handle shutdown signals from systemd (SIGTERM)
    Note: KeyboardInterrupt (SIGINT) is already handled in run_plc()
    """
    logger.info(f"🛑 Received signal {sig}, shutting down gracefully...")
    sys.exit(0)

# Register signal handler for systemd stop
signal.signal(signal.SIGTERM, signal_handler)

if __name__ == '__main__':
    # Display configuration for verification
    Config.display_config()

    logger.info("=" * 70)
    logger.info("🚀 Starting TMH PLC Polling Daemon")
    logger.info("=" * 70)
    logger.info(f"📡 Polling PLC every {Config.PLC_POLL_INTERVAL} seconds")
    logger.info(f"📤 Callbacks will be sent to SCADA at {Config.SCADA_HOST}:{Config.SCADA_PORT}")
    logger.info("=" * 70)

    # Start PLC polling daemon
    run_plc()
    while True:

        pass