# 租房管家

本地租房管理软件。用来记房源、抄水电表、出账、收款和提醒。数据保存在本机，不需要联网，运行时也不依赖第三方库。

需要 Python 3.10 或更高版本。

## 运行

在仓库根目录执行：

```bash
python main.py
```

Windows 上也可以先安装 Python，勾选 Add Python to PATH，再在本目录运行上面的命令。

## 数据放在哪里

业务数据默认在用户文档目录：

- Windows：`文档\租房管家数据\rent.db`
- 其他系统：`~/Documents/租房管家数据/rent.db`

程序升级数据库结构前，会先在同一目录生成 `.bak`。备份失败时升级会中止。回退时先关闭程序，再用备份替换 `rent.db`。程序不会自动覆盖原库。

通知配置和印章仍放在程序目录。测试时可以用 `database.DB_PATH` 指定临时库。

## 仓库结构

```text
main.py              程序入口
database.py          对外接口，测试也从这里导入
rentmgr/             数据库、金额规则、业务和界面
exporter.py          日历、CSV 和打印单
notifier.py          手机通知
tests/               金标准快照
test_*.py            红线、安全和各期专项测试
docs/使用说明.txt    给使用者的操作说明
README.txt           打包后一并带上的详细说明
build_exe.bat        Windows 文件夹版打包
```

金额按 Decimal 计算，四舍五入到分，规则是 `ROUND_HALF_UP`。

## 自检

在仓库根目录执行：

```bash
python database.py
python test_billing_safety.py
python test_data_safety.py
python test_upgrade_restore_drill.py
python tests/test_characterization_golden.py
```

Linux 上如果要跑界面测试，需要 `xvfb`：

```bash
xvfb-run -a python test_gui_billing_flow.py
```

## 打包

Windows 上双击 `build_exe.bat`。产物是文件夹版：

```text
dist\租房管家_文件夹版\租房管家.exe
```

发布时要带上整个文件夹，不能只复制 exe。

## 说明文档

- 家人使用、备份恢复、日历导出和手机通知：见 [docs/使用说明.txt](docs/使用说明.txt)
- 金额规则、打印和更多操作：见 [README.txt](README.txt)
