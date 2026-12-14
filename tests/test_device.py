from netwatch.device import detect_device, is_randomized_mac


def test_is_randomized_mac():
    assert is_randomized_mac("2a:78:fb:45:f0:9d") is True
    assert is_randomized_mac("06:69:04:a3:39:c9") is True
    assert is_randomized_mac("dc:f7:56:f2:a9:26") is False
    assert is_randomized_mac("Unknown") is False
    assert is_randomized_mac(None) is False


def test_router_by_hostname():
    assert detect_device("HuaweiTe", "_gateway", []) == "Router"
    assert detect_device("Unknown", "mikrotik-core", []) == "Router"


def test_apple_and_ios_detection():
    assert detect_device("Apple", "unknown", []) == "Apple Device"
    assert detect_device("Randomized", "Unknown", [62078], mac="06:69:04:a3:39:c9") == "iOS Device"


def test_vendors_and_random_mac():
    assert detect_device("XiaomiCo", "unknown", []) == "Xiaomi Device"
    assert detect_device("SamsungE", "unknown", []) == "Samsung Device"
    assert detect_device("Unknown", "Unknown", [], mac="2a:78:fb:45:f0:9d") == "Mobile Device (Random MAC)"
    assert detect_device("Randomized", "Unknown", [5353]) == "Mobile Device"


def test_ports_and_unknown_device():
    assert detect_device("Unknown", "unknown", [445]) == "Windows PC"
    assert detect_device("Unknown", "unknown", [22]) == "Linux Device"
    assert detect_device("Unknown", "unknown", [9100]) == "Printer"
    assert detect_device("Unknown", "unknown", [8008]) == "Cast / Smart TV"
    assert detect_device("Unknown", "unknown", [80]) == "Network Device"
    assert detect_device("Unknown", "unknown", []) == "Unknown"
