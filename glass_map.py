"""光学ガラスマップ 起動スクリプト"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import glasscat  # noqa: E402,F401  （DLLのPATHを補うため最初に読み込む）
from glasscat.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
