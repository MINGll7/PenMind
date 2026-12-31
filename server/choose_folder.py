"""Launched only on the desktop user's explicit '选择文件夹' action."""
import sys
from tkinter import Tk, filedialog


if __name__ == "__main__":
    root = Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
        folder = filedialog.askdirectory(parent=root, initialdir=sys.argv[1],
                                        title="选择知识库的新位置（空文件夹）", mustexist=True)
        if folder:
            sys.stdout.buffer.write(folder.encode("utf8"))
    finally:
        root.destroy()
