租房管家 - 阶段 A 测试与基线
================================

本目录只新增文件，不修改 database.py / main.py 等业务源码。

1) 金标准特征化（CI 必跑）
   python tests/test_characterization_golden.py
   有意更新夹具时：
   python tests/test_characterization_golden.py --update-golden

   夹具目录：tests/golden/*.json
   覆盖：租金周期矩阵、水电/汇总、完整出账、提醒+通知正文、V2→V4 金额指纹。

2) 性能基线（本地/人工；默认不进 CI，避免每次灌 3k 房源）
   python tests/bench_perf_baseline.py --rooms 3000 --bills-per-room 3

现有红线测试仍在上一级目录：
   python database.py
   python test_billing_safety.py
   python test_upgrade_restore_drill.py
