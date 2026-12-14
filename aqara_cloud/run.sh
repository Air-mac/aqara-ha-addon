#!/bin/sh
# 前台入口：直接运行主程序，日志输出到 stdout 供 HA 收集。
# 时区由 HA 通过 TZ 环境变量注入；/data/options.json 由 Supervisor 提供。
exec python3 -u /usr/lib/aqara-cloud/main.py
