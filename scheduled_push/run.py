"""
备用入口: python scheduled_push/run.py
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scheduled_push.__main__ import main

main()
