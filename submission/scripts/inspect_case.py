#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Thin wrapper: inspect /input/case.json and write /app/work/case_brief.json."""
import sys

from clean_case import main

if __name__ == "__main__":
    sys.exit(main(["inspect", *sys.argv[1:]]))
