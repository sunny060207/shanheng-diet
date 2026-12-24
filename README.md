---
title: 膳衡 · 老年慢病膳食安排
emoji: 🥗
colorFrom: green
colorTo: blue
sdk: docker
app_port: 7860
pinned: false
short_description: 按疾病、检验指标与医嘱生成一日三餐并核算营养素
---

# 膳衡 · 老年慢病膳食安排（演示版）

根据老人所患疾病、检验指标、医生医嘱，用整数规划（scipy milp）生成一日三餐并核算营养素。

- 演示账号：`演示` / `demo123456`，也可以在登录页点「注册新账号」。
- 免费空间磁盘是临时的：空间重启或重新部署后，注册账号与保存的方案会清空。
- 本空间为课程设计演示，食物成分数值为教学参考值，不用于医疗用途。

本地运行：`python app/server.py --host 0.0.0.0 --port 7860 --public --no-browser --db /data/records.db`
