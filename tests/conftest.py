"""确保从仓库外运行 pytest 时也能导入 lobster 与 lobster_book。"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)