load("@plugin", "storage")

def test_read(url):
    return storage.read(url)

def test_read_if_exists(url):
    found, value = storage.read_if_exists(url)
    return {"found": found, "value": value}

def test_has_read_if_exists():
    return hasattr(storage, "read_if_exists")
