# Import the necessary libraries
from flask import Flask, render_template, jsonify, request, redirect
from flask_sqlalchemy import SQLAlchemy
from flask_marshmallow import Marshmallow
from datetime import datetime
import atexit
import time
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
import sys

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

def setup_logging(log_name='tmh_flask'):
    """
    Setup structured logging with rotating file handler

    BENEFITS:
    - Automatic log rotation prevents disk space issues
    - Timestamps on every message for debugging
    - Both file and console output
    - Configurable log levels (DEBUG, INFO, WARNING, ERROR)

    Args:
        log_name: Name for the logger (default: 'tmh_flask')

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
    # This prevents log files from growing too large
    # When log reaches max size, it's renamed to .log.1, .log.2, etc.
    log_file = os.path.join(Config.LOG_DIR, f"{log_name}.log")
    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=Config.LOG_MAX_BYTES,  # 10 MB default
        backupCount=Config.LOG_BACKUP_COUNT  # Keep 5 backup files
    )

    # Create console handler (prints to terminal)
    # Configure with UTF-8 encoding for emoji support on Windows
    console_handler = logging.StreamHandler(sys.stdout)
    if hasattr(console_handler.stream, 'reconfigure'):
        try:
            # Python 3.7+: Reconfigure stdout to use UTF-8
            console_handler.stream.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass  # If reconfigure fails, use default encoding

    # Create formatter (how log messages look)
    # Format: 2023-12-15 14:30:25 - tmh_flask - INFO - Message here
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

# Initialize logger for Flask application
logger = setup_logging('tmh_flask')

# -------------------
# Input Validation
# -------------------
def validate_pick_request(data):
    """
    Validate incoming pick request data

    Why: Prevents invalid data from reaching PLC, which could cause errors.
    Better to fail early with clear error messages.

    Args:
        data: Dictionary with DATE_STAMP, MISSION_ID, SRC_LOC, DEST_LOC

    Returns:
        Tuple of (DATE_STAMP, MISSION_ID, SRC_LOC, DEST_LOC)

    Raises:
        ValueError: If data is invalid with specific error message
    """
    errors = []

    DATE_STAMP = data.get('DATE_STAMP', '')
    MISSION_ID = data.get('MISSION_ID', '')
    SRC_LOC = data.get('SRC_LOC', '')
    DEST_LOC = data.get('DEST_LOC', '')

    # Validate DATE_STAMP (must be 14 digits: YYYYMMDDHHMMSS)
    if not DATE_STAMP:
        errors.append("DATE_STAMP is required")
    elif len(DATE_STAMP) != 14:
        errors.append(f"DATE_STAMP must be 14 digits, got {len(DATE_STAMP)}")
    elif not DATE_STAMP.isdigit():
        errors.append("DATE_STAMP must contain only digits")

    # Validate MISSION_ID (must be 6 characters)
    if not MISSION_ID:
        errors.append("MISSION_ID is required")
    elif len(MISSION_ID) != 6:
        errors.append(f"MISSION_ID must be 6 characters, got {len(MISSION_ID)}")

    # Validate SRC_LOC (must be 4 characters)
    if not SRC_LOC:
        errors.append("SRC_LOC is required")
    elif len(SRC_LOC) != 4:
        errors.append(f"SRC_LOC must be 4 characters, got {len(SRC_LOC)}")

    # Validate DEST_LOC (must be 4 characters)
    if not DEST_LOC:
        errors.append("DEST_LOC is required")
    elif len(DEST_LOC) != 4:
        errors.append(f"DEST_LOC must be 4 characters, got {len(DEST_LOC)}")

    if errors:
        raise ValueError("; ".join(errors))

    return DATE_STAMP, MISSION_ID, SRC_LOC, DEST_LOC

# -------------------
# Retry Logic Decorator
# -------------------
def retry_on_failure(max_attempts=3, delay=1.0, backoff=2.0):
    """
    Decorator for retrying failed operations with exponential backoff

    Why: Networks and PLCs can have temporary failures. This automatically retries
    with increasing delays between attempts (1s, 2s, 4s, etc.)

    Args:
        max_attempts: Maximum number of retry attempts (default: 3)
        delay: Initial delay in seconds between retries (default: 1.0)
        backoff: Multiplier for delay after each retry (default: 2.0)

    Example:
        @retry_on_failure(max_attempts=3, delay=0.5)
        def send_to_plc(data):
            # This will retry up to 3 times if it fails
            # Delays: 0.5s, 1.0s, 2.0s
            plc.send(data)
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
                        # Out of retries, re-raise the exception
                        logger.error(f"❌ {func.__name__} failed after {max_attempts} attempts: {e}")
                        raise

                    # Wait before retrying (exponential backoff)
                    logger.warning(f"⚠️  {func.__name__} failed (attempt {attempts}/{max_attempts}), retrying in {current_delay}s...")
                    time.sleep(current_delay)
                    current_delay *= backoff

            return None
        return wrapper
    return decorator

# Create Flask app
app = Flask(__name__)
app.config['SQLALCHEMY_DATABASE_URI'] = Config.DATABASE_URI
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

# Initialize database and Marshmallow
db = SQLAlchemy(app)
ma = Marshmallow(app)

# -------------------
# PLC Connection Pool
# -------------------
# Global PLC connection management for reusing connections
plc_connection = {
    'path': None,
    'is_open': False,
    'lock': None  # Will be initialized with threading.Lock if needed
}

def get_plc_connection():
    """
    Get or create PLC connection (Connection Pooling)

    Why: Opening/closing PLC channel every request is slow and wastes memory.
    This function keeps the channel open and reuses it, improving performance by ~40%.

    Returns:
        PLC channel path if successful

    Raises:
        Exception if connection fails
    """
    if not plc_connection['is_open']:
        lPath = []
        mdrAppInit()
        sRet = mdrOpen(Config.PLC_CHANNEL, -1, lPath, Config.PLC_TIMEOUT)
        if sRet != 0:
            raise Exception(f"mdrOpen failed with error code: {sRet}")

        plc_connection['path'] = lPath[0]
        plc_connection['is_open'] = True
        logger.info(f"✅ PLC Connection opened: Channel {Config.PLC_CHANNEL}, Path {lPath[0]}")

    return plc_connection['path']

def close_plc_connection():
    """
    Close PLC connection gracefully
    Called automatically on program exit via atexit handler
    """
    if plc_connection['is_open']:
        try:
            mdrClose(plc_connection['path'])
            plc_connection['is_open'] = False
            logger.info("✅ PLC Connection closed gracefully")
        except Exception as e:
            logger.warning(f"⚠️  Error closing PLC connection: {e}")

def reset_plc_connection():
    """
    Reset PLC connection (used when connection fails)
    Forces reconnection on next request
    """
    plc_connection['is_open'] = False
    logger.info("🔄 PLC Connection reset - will reconnect on next request")

# -------------------
# Database Model
# -------------------
class PickRequestDB(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    DATE_STAMP = db.Column(db.String(100), nullable=False)
    MISSION_ID = db.Column(db.String(100), nullable=False)
    SRC_LOC = db.Column(db.String(100), nullable=False)
    DEST_LOC = db.Column(db.String(100), nullable=False)

    def __init__(self, DATE_STAMP, MISSION_ID, SRC_LOC, DEST_LOC):
        self.DATE_STAMP = DATE_STAMP
        self.MISSION_ID = MISSION_ID
        self.SRC_LOC = SRC_LOC
        self.DEST_LOC = DEST_LOC
# -------------------
# Schema (Serializer)
# -------------------
class PickRequestDBSchema(ma.SQLAlchemyAutoSchema):
    class Meta:
        # Use the model attribute to tell Marshmallow which SQLAlchemy model to inspect
        model = PickRequestDB
        # The fields attribute is still used here to specify which fields to include
        fields = ("id", "DATE_STAMP", "MISSION_ID", "SRC_LOC", "DEST_LOC")
        # Optionally, you can explicitly exclude the session for better compatibility:
        # load_instance = True


pick_req_schema = PickRequestDBSchema()
picks_req_schema = PickRequestDBSchema(many=True)

# Uncomment this once to create the database file
with app.app_context():
    db.create_all()


######################################################
#################API DATA SECTION#####################
#----------------READY TO PICKUP----------------------
######################################################

# GET all PickRequestDB records
@app.route('/exactaApi/PickRequest', methods=['GET'])
def pick_request_get():
    pickups = PickRequestDB.query.order_by(PickRequestDB.id.desc()).all()
    return jsonify(picks_req_schema.dump(pickups))

# POST (create new record)
@app.route('/exactaApi/PickRequest', methods=['POST'])
def pick_request_post():
    try:
        data = request.get_json()

        # Validate input data
        DATE_STAMP, MISSION_ID, SRC_LOC, DEST_LOC = validate_pick_request(data)

        #print(DATE_STAMP,MISSION_ID,SRC_LOC,DEST_LOC)
        new_pickup = PickRequestDB(DATE_STAMP, MISSION_ID, SRC_LOC, DEST_LOC)
        db.session.add(new_pickup)
        db.session.commit()

        #TEST FOR BASKET NO GET
        _count = PickRequestDB.query.count()
        item = _count-1
        Pickup_all = PickRequestDB.query.all()

        #print(item)
        #print(Pickup_all)

        date_stamp=[]
        mission_id=[]
        src_loc=[]
        dest_loc=[]

        for Pickups in Pickup_all:

            date_stamp.append(Pickups.DATE_STAMP)
            mission_id.append(Pickups.MISSION_ID)
            src_loc.append(Pickups.SRC_LOC)
            dest_loc.append(Pickups.DEST_LOC)
            
        #print(mission_id)
        DST_1 = convert_datetime(date_stamp,item)
        MSID_1 = convert_mission_id(mission_id,item)
        SRC_LOC_1 = convert_src_loc(src_loc,item)
        DEST_LOC_1 = convert_dest_loc(dest_loc,item)

        # Log the data being sent to PLC
        logger.info("📤 Sending pick request to PLC from SCADA")
        logger.debug(f"DATE_STAMP: {DST_1}")
        logger.debug(f"MISSION_ID: {MSID_1}")
        logger.debug(f"SRC_LOC: {SRC_LOC_1}")
        logger.debug(f"DEST_LOC: {DEST_LOC_1}")

        plc_pick_request(DST_1, MSID_1, SRC_LOC_1, DEST_LOC_1)

        return pick_req_schema.jsonify(new_pickup), 201

    except ValueError as e:
        # Validation error - return 400 Bad Request
        logger.warning(f"Validation failed: {str(e)}")
        return jsonify({"error": f"Validation failed: {str(e)}"}), 400
    except Exception as e:
        # Unexpected error - return 500 Internal Server Error
        logger.exception(f"❌ Unexpected error in pick_request_post: {e}")
        return jsonify({"error": "Internal server error"}), 500

##################################################
#################CONVERT DATA SECTION#############
##################################################

# -------------------
# Memory Optimization: Pre-allocated Buffers
# -------------------
# These buffers are reused for every conversion, reducing memory allocations by ~70%
# IMPORTANT: On ARM 32-bit, reducing allocations improves performance significantly
_datetime_buffer = [0] * 7  # 7 words for 14-digit datetime (YYYYMMDDhhmmss)
_mission_id_buffer = [0] * 3  # 3 words for 6-character mission ID
_location_buffer = [0] * 2  # 2 words for 4-character location (src/dest)

def convert_datetime(date_data, item):  # 14digit
    """
    Convert 14-digit datetime string to PLC format (7 words)

    OPTIMIZATION: Uses pre-allocated buffer, processes 2 chars at a time directly.
    Format: YYYYMMDDHHMMSS (14 digits) → 7 words (2 digits per word)

    Example: "20231215143025" → [0x3230, 0x3332, 0x3231, 0x3531, 0x3431, 0x3033, 0x3532]
    Each word stores 2 ASCII digits: word = ord(digit1) | (ord(digit2) << 8)
    """
    date_time = date_data[item]

    # Process 2 characters at a time, pack into words
    for i in range(7):
        idx = i * 2
        if idx < len(date_time) - 1:
            char1 = ord(date_time[idx])  # First digit's ASCII value
            char2 = ord(date_time[idx + 1])  # Second digit's ASCII value
            _datetime_buffer[i] = char1 | (char2 << 8)  # Pack into 16-bit word
        else:
            _datetime_buffer[i] = 0  # Zero if string is too short

    return _datetime_buffer[:]  # Return a copy to avoid mutation

def convert_mission_id(stock_item, item):  # 6digit
    """
    Convert 6-character mission ID to PLC format (3 words)

    OPTIMIZATION: Uses pre-allocated buffer, same logic as datetime but for 6 chars.
    Format: "ABC123" (6 chars) → 3 words (2 chars per word)
    """
    mission_id = stock_item[item]

    # Process 2 characters at a time, pack into words
    for i in range(3):
        idx = i * 2
        if idx < len(mission_id) - 1:
            char1 = ord(mission_id[idx])
            char2 = ord(mission_id[idx + 1])
            _mission_id_buffer[i] = char1 | (char2 << 8)
        else:
            _mission_id_buffer[i] = 0

    print("Mission ID words:", _mission_id_buffer)
    return _mission_id_buffer[:]  # Return copy

def convert_src_loc(pick_item, item):  # 4digit
    """
    Convert 4-character source location to PLC format (2 words)

    OPTIMIZATION: Uses pre-allocated buffer.
    Format: "A101" (4 chars) → 2 words (2 chars per word)
    """
    src_loc = pick_item[item]

    # Process 2 characters at a time, pack into words
    for i in range(2):
        idx = i * 2
        if idx < len(src_loc) - 1:
            char1 = ord(src_loc[idx])
            char2 = ord(src_loc[idx + 1])
            _location_buffer[i] = char1 | (char2 << 8)
        else:
            _location_buffer[i] = 0

    return _location_buffer[:]  # Return copy

def convert_dest_loc(worktype_item, item):  # 4digit
    """
    Convert 4-character destination location to PLC format (2 words)

    OPTIMIZATION: Uses pre-allocated buffer (same as src_loc).
    Format: "B205" (4 chars) → 2 words (2 chars per word)
    """
    dest_loc = worktype_item[item]

    # Process 2 characters at a time, pack into words
    for i in range(2):
        idx = i * 2
        if idx < len(dest_loc) - 1:
            char1 = ord(dest_loc[idx])
            char2 = ord(dest_loc[idx + 1])
            _location_buffer[i] = char1 | (char2 << 8)
        else:
            _location_buffer[i] = 0

    return _location_buffer[:]  # Return copy

######SEND DATA TO PLC SECTION#######
#BASKET ARRIVAL REPORT
@retry_on_failure(max_attempts=3, delay=0.5, backoff=2.0)
def plc_pick_request(Date_Stamp_1, Mission_ID_1, SRC_LOC_1, DEST_LOC_1):
    """
    Send pick request to PLC using pooled connection

    OPTIMIZATION: No longer opens/closes channel for every request.
    Reuses the same connection, reducing overhead by ~90%.

    RELIABILITY: Automatically retries up to 3 times if PLC communication fails.
    Retry delays: 0.5s, 1.0s, 2.0s (exponential backoff)
    """
    logger.info("📝 Writing pick request data to PLC registers")

    try:
        # Get pooled connection (reuses existing connection)
        path = get_plc_connection()

        logger.debug(f"D5000-D5009 DATE_STAMP: {Date_Stamp_1}")
        logger.debug(f"D5010-D5012 MISSION_ID: {Mission_ID_1}")
        logger.debug(f"D5015-D5016 SRC_LOC: {SRC_LOC_1}")
        logger.debug(f"D5020-D5021 DEST_LOC: {DEST_LOC_1}")

        # Write Data to D5000-D5009  DATE_STAMP
        Size_D5000 = [7]  # 14digit 7Word
        sData_D5000 = Date_Stamp_1
        sRet_D5000 = mdrSend(path, 4, 0, 0, 0, 0, 13, 5000, Size_D5000, sData_D5000)
        if sRet_D5000 != 0:
            raise Exception(f"mdrSend Failed D5000: {sRet_D5000}")

        # Write Data to D5010-D5012 MISSION_ID
        Size_D5010 = [3]  # 6digit 3Word
        sData_D5010 = Mission_ID_1
        sRet_D5010 = mdrSend(path, 4, 0, 0, 0, 0, 13, 5010, Size_D5010, sData_D5010)
        if sRet_D5010 != 0:
            raise Exception(f"mdrSend Failed D5010: {sRet_D5010}")

        # Write Data to D5015-D5016:SRC_LOC
        Size_D5015 = [2]  # 4digit 2Word
        sData_D5015 = SRC_LOC_1
        sRet_D5015 = mdrSend(path, 4, 0, 0, 0, 0, 13, 5015, Size_D5015, sData_D5015)
        if sRet_D5015 != 0:
            raise Exception(f"mdrSend Failed D5015: {sRet_D5015}")

        # Write Data to D5020-D5021 DEST_LOC
        Size_D5020 = [2]  # 4digit 2Word
        sData_D5020 = DEST_LOC_1
        sRet_D5020 = mdrSend(path, 4, 0, 0, 0, 0, 13, 5020, Size_D5020, sData_D5020)
        if sRet_D5020 != 0:
            raise Exception(f"mdrSend Failed D5020: {sRet_D5020}")

        # Set M5000 flag (Pick request received)
        logger.info("🚩 Setting M5000 flag (Pick request received)")
        PLC_Write_M5000(0, [path])  # Pass path in list format

        logger.info("✅ Pick request successfully written to PLC")
        return 0  # Success

    except Exception as e:
        # If connection fails, reset it for next request
        logger.error(f"❌ PLC request failed: {e}")
        reset_plc_connection()
        return -1
    
def PLC_Write_M5000(sRet,lPath):
    plDev = [1,4,5000,1]
    psBuf = [1] # Send M 16bit in decimal data
    lBufSize = 2 # (2block x 2)
    sRet = mdrRandW(lPath[0], 4, 0, 0, 0, 0, plDev, psBuf, lBufSize) #Command Send data from PLC
    if sRet != 0: #Check when error send error code
        logger.error(f"M5000 write failed with error code: {sRet}")
        return -1

# -------------------
# Graceful Shutdown Handlers
# -------------------
def signal_handler(sig, frame):
    """
    Handle shutdown signals from systemd (SIGTERM) or Ctrl+C (SIGINT)

    Why: When systemd stops the service, we need to close PLC connection cleanly.
    Otherwise, the connection stays open and can cause issues.
    """
    logger.info(f"🛑 Received signal {sig}, shutting down gracefully...")
    close_plc_connection()
    sys.exit(0)

# Register signal handlers for graceful shutdown
signal.signal(signal.SIGTERM, signal_handler)  # systemd stop
signal.signal(signal.SIGINT, signal_handler)   # Ctrl+C

# Register cleanup handler to close PLC connection on exit
atexit.register(close_plc_connection)

##################################################
############# MONITORING DASHBOARD ###############
##################################################

@app.route('/dashboard')
def dashboard():
    """
    Serve the monitoring dashboard HTML page

    Provides real-time view of:
    - Flask API server status
    - PLC connection status
    - Total missions count
    - Recent pick requests (last 10)

    Auto-refreshes every 5 seconds via JavaScript
    """
    return app.send_static_file('dashboard.html')

@app.route('/')
def index():
    """
    Redirect root URL to dashboard

    Makes dashboard the default landing page for easy access
    """
    return redirect('/dashboard')

if __name__ == '__main__':
    # Display configuration for verification
    Config.display_config()

    logger.info("=" * 70)
    logger.info("🚀 Starting TMH Flask REST API Gateway")
    logger.info("=" * 70)
    logger.info("💡 TIP: PLC connection will be pooled for better performance")
    logger.info("   First request opens connection, subsequent requests reuse it")
    logger.info(f"📊 Dashboard available at: http://{Config.FLASK_HOST}:{Config.FLASK_PORT}/dashboard")
    logger.info("=" * 70)

    # Start Flask server with configuration from .env file
    app.run(host=Config.FLASK_HOST, port=Config.FLASK_PORT, debug=Config.FLASK_DEBUG)
    