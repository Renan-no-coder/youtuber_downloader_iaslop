from pathlib import Path
import subprocess
import sys
from PIL import Image


def prepare_icon() -> Path | None:
  ico_path = Path("assets/app.ico")
  if ico_path.exists():
    return ico_path

  for candidate in (
      Path("assets/app.png"),
      Path("assets/icon.png"),
      Path("assets/historico.png"),
      Path("assets/baixar_novamente.png"),
  ):
    if candidate.exists():
      img = Image.open(candidate).convert("RGBA")
      img.save(
          ico_path,
          format="ICO",
          sizes=[(256, 256), (128, 128), (64, 64), (32, 32), (16, 16)],
      )
      return ico_path

  return None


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

  icon_path = prepare_icon()
  if icon_path is not None:
    cmd.extend(["--icon", str(icon_path)])

  subprocess.run(cmd, check=True)


if __name__ == "__main__":
  main()
