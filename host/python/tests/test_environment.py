from openjarvis_esp32_host import __version__


def test_host_package_imports_with_version() -> None:
    assert __version__ == "0.1.0"
