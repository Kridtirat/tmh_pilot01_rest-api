"""
Mock PLC Driver for Windows Development
This simulates the CITL_LinuxPy library behavior for testing without real PLC hardware
"""
import logging

# Setup logger
logger = logging.getLogger('mock_plc')

# Mock global state to simulate PLC memory
_mock_registers = {}  # D-registers (words)
_mock_bits = {}  # M-bits (binary)
_mock_channel = None


def mdrAppInit():
    """
    Mock: Initialize MDR application
    Real function initializes the PLC communication library
    """
    logger.debug("Mock PLC: mdrAppInit() called - Library initialized")
    return 0  # 0 = success


def mdrOpen(channel, param, path_list, timeout):
    """
    Mock: Open PLC communication channel

    Args:
        channel: Channel number (e.g., 12)
        param: Parameter (usually -1)
        path_list: Output list that receives the channel path
        timeout: Communication timeout in milliseconds

    Returns:
        0 on success, non-zero on error
    """
    global _mock_channel
    _mock_channel = channel
    path_list.append(channel)  # Add channel to path list (this is how real function works)
    logger.info(f"Mock PLC: Opened channel {channel} with timeout {timeout}ms")
    logger.info(f"Mock PLC: Path list = {path_list}")
    return 0  # Success


def mdrClose(path):
    """
    Mock: Close PLC communication channel

    Args:
        path: Channel path to close

    Returns:
        0 on success
    """
    logger.info(f"Mock PLC: Closed channel {path}")
    return 0


def mdrSend(path, cmd, subcommand, p1, p2, p3, dev_type, register, size, data):
    """
    Mock: Write data to PLC D-registers (word data)

    Args:
        path: Channel path
        cmd: Command code
        subcommand: Sub-command code
        p1-p3: Parameters
        dev_type: Device type (13 = D-register)
        register: Starting register number (e.g., 5000 for D5000)
        size: Array with number of words to write
        data: List of integer values to write

    Returns:
        0 on success
    """
    num_words = size[0] if isinstance(size, list) else size
    _mock_registers[register] = data[:num_words]  # Store in mock memory

    logger.debug(f"Mock PLC: Wrote to D{register} ({num_words} words)")
    logger.debug(f"Mock PLC: Data = {data[:num_words]}")

    return 0  # Success


def mdrReceive(path, cmd, sub, p1, p2, p3, dev_type, register, size, result_list):
    """
    Mock: Read data from PLC D-registers (word data)

    Args:
        path: Channel path
        cmd: Command code
        sub: Sub-command
        p1-p3: Parameters
        dev_type: Device type (13 = D-register)
        register: Starting register number
        size: Array with buffer size
        result_list: Output list that receives the data

    Returns:
        0 on success
    """
    # Check if register has custom data set via set_mock_register()
    if register in _mock_registers:
        # Return custom data that was set
        data = _mock_registers[register]
        result_list.extend(data[:size[0]])  # Respect size limit
        logger.debug(f"Mock PLC: Read D{register} (custom) = {data}")
    elif register == 5065:
        # Return mock mission ID data for D5065 (mission complete callback)
        # Only if no custom data was set
        # Simulate mission ID "ABC123" encoded as 16-bit words
        mock_mission = "ABC123"
        for i in range(0, len(mock_mission), 2):
            char1 = ord(mock_mission[i]) if i < len(mock_mission) else 0
            char2 = ord(mock_mission[i+1]) if i+1 < len(mock_mission) else 0
            word_value = char1 | (char2 << 8)  # Pack 2 chars into 1 word
            result_list.append(word_value)

        # Fill remaining words with nulls
        while len(result_list) < 6:
            result_list.append(0)

        logger.debug(f"Mock PLC: Read D{register} (default) = {mock_mission}")
    else:
        # Return zeros for other registers
        data = [0] * size[0]
        result_list.extend(data)
        logger.debug(f"Mock PLC: Read D{register} = {data}")

    return 0  # Success


def mdrRandR(path, cmd, sub, p1, p2, p3, dev_list, result_list, size):
    """
    Mock: Random read M-bits (binary data)

    Args:
        path: Channel path
        cmd: Command code
        sub: Sub-command
        p1-p3: Parameters
        dev_list: List specifying which M-bits to read
                  Format: [count, device_type, bit_number, bit_count, ...]
        result_list: Output list that receives bit values
        size: Buffer size

    Returns:
        0 on success
    """
    # Extract bit numbers from dev_list
    # Format: [2, 4, 5001, 1, 4, 5100, 1]
    # Means: Read 2 bits: M5001 (1 bit), M5100 (1 bit)

    count = dev_list[0] if len(dev_list) > 0 else 0
    bits_read = []

    for i in range(count):
        # Calculate index in dev_list: 1 + (i * 3)
        # Each bit entry has 3 values: device_type, bit_number, bit_count
        idx = 1 + (i * 3)
        if idx + 1 < len(dev_list):
            bit_number = dev_list[idx + 1]
            # Return 0 for all bits (simulate no events)
            # In real testing, you can set _mock_bits[bit_number] = 1 to trigger events
            bit_value = _mock_bits.get(bit_number, 0)
            bits_read.append(bit_value)

    result_list.extend(bits_read)
    logger.debug(f"Mock PLC: Random read M-bits = {bits_read}")

    return 0  # Success


def mdrRandW(path, cmd, sub, p1, p2, p3, dev_list, data_list, size):
    """
    Mock: Random write M-bits (binary data)

    Args:
        path: Channel path
        cmd: Command code
        sub: Sub-command
        p1-p3: Parameters
        dev_list: List specifying which M-bits to write
                  Format: [count, device_type, bit_number, bit_count]
        data_list: List of values to write
        size: Data size

    Returns:
        0 on success
    """
    # Extract bit number from dev_list
    # Format: [1, 4, 5000, 1] means: Write 1 bit at M5000
    if len(dev_list) >= 3:
        bit_number = dev_list[2]
        bit_value = data_list[0] if data_list else 0
        _mock_bits[bit_number] = bit_value  # Store in mock memory
        logger.debug(f"Mock PLC: Wrote M{bit_number} = {bit_value}")

    return 0  # Success


# Helper functions for testing

def set_mock_bit(bit_number, value):
    """
    Helper: Set a mock M-bit value for testing
    Example: set_mock_bit(5001, 1) to trigger pick complete event
    """
    _mock_bits[bit_number] = value
    logger.info(f"Mock PLC: Set M{bit_number} = {value}")


def set_mock_register(register, data):
    """
    Helper: Set mock D-register values for testing
    Example: set_mock_register(5065, [encoded_mission_id])
    """
    _mock_registers[register] = data
    logger.info(f"Mock PLC: Set D{register} = {data}")


def get_mock_state():
    """
    Helper: Get current mock PLC state for debugging
    Returns dictionary with registers and bits
    """
    return {
        'registers': _mock_registers.copy(),
        'bits': _mock_bits.copy(),
        'channel': _mock_channel
    }


def reset_mock_state():
    """
    Helper: Reset all mock PLC memory (useful between tests)
    """
    global _mock_registers, _mock_bits, _mock_channel
    _mock_registers = {}
    _mock_bits = {}
    _mock_channel = None
    logger.info("Mock PLC: State reset")


if __name__ == '__main__':
    # Test the mock driver
    print("Testing Mock PLC Driver")
    print("=" * 50)

    # Test basic operations
    mdrAppInit()

    path_list = []
    mdrOpen(12, -1, path_list, 100)
    print(f"Path: {path_list}")

    # Test write
    mdrSend(path_list[0], 4, 0, 0, 0, 0, 13, 5000, [7], [1, 2, 3, 4, 5, 6, 7])

    # Test read
    result = []
    mdrReceive(path_list[0], 4, 0, 0, 0, 0, 13, 5065, [6], result)
    print(f"Read result: {result}")

    # Test bits
    mdrRandW(path_list[0], 4, 0, 0, 0, 0, [1, 4, 5000, 1], [1], 2)

    bit_result = []
    mdrRandR(path_list[0], 4, 0, 0, 0, 0, [2, 4, 5001, 1, 4, 5100, 1], bit_result, 4)
    print(f"Bits read: {bit_result}")

    mdrClose(path_list[0])

    print("=" * 50)
    print("Mock PLC Driver test complete!")
