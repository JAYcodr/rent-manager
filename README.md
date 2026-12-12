# 租房管家

[下载图文使用说明书（PDF，12 页）](docs/RentManager-Guide.pdf) · 安装后可在开始菜单搜索「租房管家使用说明书」。

本地租房管理软件。用来记房源、抄水电表、出账、收款、退租结算和提醒。
数据保存在本机，不需要联网，运行时也不依赖第三方库。

需要 Python 3.10 或更高版本。

## 简洁模式

Vue 桌面版启动时默认打开「收租本」。首次使用先添加房间和租客，点「算房租水电」记下本期账单。点房号查看收款单。「收到钱了」默认填入还差的金额，分次收款直接改成实际收到的数。「晚点收」先核对日期再确认。「复制微信账单」只复制文字，需自己粘贴发送。

收款后底部提示保留 20 秒，点「撤回刚才操作」仅撤回最后一次收款及其抹零；新提示可能提前替换它。左下角切换到完整模式可查看合同提醒、备份、批量出账。完整账单记录中的「撤销收款」会撤销整单所有收款，操作前需确认。

## 手机通知

首页右上角「手机通知」可预览、试发、保存。发件人使用 QQ 邮箱 SMTP 授权码，收件人只需在微信检查「QQ 邮箱提醒」绑定。可以用不同邮箱，收件地址留空则发给自己。授权码按旧版格式明文保存在本地数据目录，不要把配置放进公开安装包或仓库。详见 README.txt 第十五节。

应用运行时启动 10 秒后检查，此后每 5 分钟检查一次。按电脑本地时间检查，每天最多自动发一封。新配置默认交租到期才提醒，旧版提前天数保留，设为 0 即关闭预告。每笔账单、待出账或合同提前最多预告一次，到期再提醒，之后未处理每隔 7 天合并提醒。部分收款只更新余额，结清停止，延期按新日期算。离线恢复只发一封，从成功发送日重新计时。手动立即推送会重计间隔；断网恢复后重试。手动强制发送可能重复。关闭软件不发送，休眠期间暂停。邮件列出待收余额、待出账和合同到期提醒，不含电话和备注。微信能否弹窗请在收件手机验证。

## 功能

- **散租出账（Vue 桌面版）**：在「抄表出账」勾选「自定义本单租期」，选起止日（含当天）。整月按月租，剩余天数按月租 ÷ 30 折算，合计四舍五入到分。自定义只影响这一张单。有租期的账单收齐后，勾选自动更新时按截止日次日推进交租日，不回退。
- **改日期或晚点收**：打开「收款单 → 调整租期 / 延期收款」。延期只改应收日，保留欠款，不自动并入下张账单。点「延期到下月」从原应收日和今天中较晚的一天顺延一个月，月底无对应日期取月末。修改租期会按当前月租重算，有收款或抹零时不能直接改租期。

- **房源**：房号、租客、押金、水电与热水单价、固定杂费、合同起止日、付款周期（月付 / 季付 / 半年付 / 年付）
- **出账**：按冷水 / 热水 / 电表分表抄读，填完即时算金额；支持换表、同月多张不重叠账单、批量抄表出账
- **收款**：部分收款、抹零、收款方式、撤销收款；收齐后按付款周期顺延下次交租日，可撤销顺延
- **退租与入住**：押金 − 未结 − 扣款算出应退（可为负），末期账单与结算单一起生成；新租客入住不改历史账单上的租客名
- **收支**：年度看板（已收 / 欠收 / 支出 / 净收入）、支出台账、收费模板、收据的印章与收款码
- **提醒**：首页分「该收款 / 该出账 / 合同到期」；可选 QQ 邮箱推送到微信
- **导出**：日历 .ics、账单 CSV、可直接打印或存 PDF 的结算单 HTML
- **安全**：有历史记录的房源只能停用不能删除；单实例锁；升级前自动备份，备份失败即中止

## 界面

新桌面端（pywebview + Vue 3，V4 精修青绿 · 长辈友好）。下面都是本机实际运行的截图。

**今日待办** —— 一张屏看清今天该收谁的钱、该给谁出账、哪份合同快到期：

![今日待办](docs/screenshots/01-todo.png)

**全部房间** —— 门牌卡片式，直接标出尚欠金额与付款周期，点门牌号可收款、续签、退租：

![全部房间](docs/screenshots/02-rooms.png)

**抄表出账** —— 填完读数即时算账，右侧同步预览带电子签名与印章的纸质收款单：

![抄表出账](docs/screenshots/03-billing.png)

**收支账本** —— 年度已收 / 支出 / 净收与月度走势，支出可登记与删除：

![收支账本](docs/screenshots/04-ledger.png)

**登记收款** —— 支持分次收款与抹零，收齐后自动顺延下次交租日：

![登记收款](docs/screenshots/05-payment-modal.png)

## 运行

**新桌面端**（pywebview + Vue，即上面截图那套界面）：

```bash
python -m pip install -r requirements-desktop.txt
cd frontend && npm ci && npm run build && cd ..
python desktop_app.py
```

Windows 用户也可以直接装 Release 里的 `RentManager-Setup-<版本>_x64.exe`，不用装 Python。

**原有 Tk 界面**（无第三方依赖，仍在维护）：

```bash
python main.py
```

Windows 上也可以先安装 Python，勾选 Add Python to PATH，再在本目录运行上面的命令。

## 数据放在哪里

业务数据默认在用户文档目录：

- Windows：`文档\租房管家数据\rent.db`
- 其他系统：`~/Documents/租房管家数据/rent.db`

导出目录 `exports\`、通知配置和界面偏好仍在程序目录。
如果程序目录里有旧版本的 `rent.db`，首次启动会校验后迁移到文档目录，
旧文件改名为 `rent.db.migrated-<时间戳>` 保留；两边都有且内容不同时拒绝启动，
不会自动合并。

程序升级数据库结构前会先在同一目录生成 `.bak`，备份失败时升级会中止。
正常关闭程序会留最近 7 份 `rent.db.auto-*.bak`。回退时先关闭程序，
再用备份替换 `rent.db`——程序不会自动覆盖原库。

测试时可以用 `database.DB_PATH` 指定临时库。

## 仓库结构

```text
main.py              程序入口
database.py          对外接口，测试也从这里导入
rentmgr/             数据库、金额规则、业务和界面
exporter.py          日历、CSV 和打印单
notifier.py          手机通知
tests/               金标准快照与性能基线
test_*.py            红线、安全和各期专项测试
docs/使用说明.txt    给使用者的操作说明
README.txt           打包后一并带上的详细说明
build_exe.bat        Windows 文件夹版打包
```

金额按 Decimal 计算，四舍五入到分，规则是 `ROUND_HALF_UP`。

## 自检

在仓库根目录执行（Windows 上建议先设 `PYTHONUTF8=1`）：

```bash
python database.py
python test_billing_safety.py
python test_data_safety.py
python test_flow_redlines.py
python test_upgrade_restore_drill.py
python tests/test_characterization_golden.py
python test_p1_safety.py
python test_p2_ux.py
python test_p3_history.py
python test_p4_collect.py
python test_p5_checkout.py
python test_p6_stats.py
python test_p7_cycle.py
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

新桌面端（pywebview + Vue）用 `build_desktop_exe.bat` 打包，产物在
`dist\租房管家_桌面版\`。

## Windows 安装包（Release）

每次推送 `v*` 标签，GitHub Actions 会在 Windows runner 上构建并上传一个
**可直接双击安装的 EXE**，放在 Release 页面：

```text
RentManager-Setup-<版本>_x64.exe
```

安装包由 PyInstaller + Inno Setup 生成，包含：

- 选择安装目录、开始菜单、桌面快捷方式（默认勾选）、卸载程序；
- Python 运行时、Vue 前端资源、pywebview 依赖全部内置；
- WebView2 运行时使用**离线 standalone 安装器**一并打包，只有系统缺失时才静默安装，
  安装和运行都不需要联网（QQ 邮箱通知是可选功能，开启时才需要网络）；
- 数据保存在 `文档\租房管家数据`，卸载不会删除数据。

安装包没有购买代码签名证书，SmartScreen 提示时选择「更多信息 → 仍要运行」。
本地手动构建安装包需要 Windows + Inno Setup 6.5+，并把 WebView2 standalone
放到 `installer\vendor\`，然后执行 `ISCC.exe installer\rentmgr.iss`；
CI 的 `release.yml` 会自动完成这些步骤。

## 说明文档

- 家人使用、数据位置、备份恢复、收款退租、手机通知：见 [docs/使用说明.txt](docs/使用说明.txt)
- 金额规则、打印、发版验收清单等完整说明：见 [README.txt](README.txt)

## 版本号规则

语义化版本 `主版本.次版本.修订号`，发版只用打标签（`v` 前缀）：

| 类型 | 怎么进位 | 例子 | 用于 |
|---|---|---|---|
| 修订版 | 第三位 +1 | `v1.1.1`、`v1.1.2` | 修 bug、改文案、调样式、补测试这类小修小补 |
| 功能版 | 第二位 +1，第三位归零 | `v1.2.0` | 新增功能、一般功能 PR 合并 |
| 大版本 | 第一位 +1，后两位归零 | `v2.0.0` | 架构重写、数据格式不兼容、需要用户迁移的改动 |

- 预发布加后缀并按 Pre-release 发布，例如 `v1.2.0-rc.1`。
- 发版动作只有一步：`git tag v1.1.1 && git push origin v1.1.1`，CI 会构建
  文件夹版 / 桌面版 / 离线安装包并发布到 Release。
- 当前版本：`v1.2.0`（简洁收租本、手机通知与图文说明书）。
