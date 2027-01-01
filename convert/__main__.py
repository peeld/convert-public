"""python -m convert  is the same as  python -m convert.engine.check"""
import sys

from .engine.check import main

sys.exit(main(sys.argv[1:]))
