#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Thin wrapper: verify result.json against output_contract and quality_report."""
import sys

from clean_case import main

if __name__ == "__main__":
    sys.exit(main(["verify", *sys.argv[1:]]))
