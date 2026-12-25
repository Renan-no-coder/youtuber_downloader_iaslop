import subprocess
import sys


def main() -> None:
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onefile",
        "--windowed",
        "--name",
        "YouTube_Downloader",
        "--collect-all",
        "PIL",
        "--add-data",
        "assets;assets",
        "--add-data",
        "lang;lang",
        "YouTube_Downloader_GUI.py",
    ]
    subprocess.run(cmd, check=True)


if __name__ == "__main__":
    main()
