<p align="center">
  <img src="docs/hero.png" alt="Lobster Book — 本地 AI 写书桌面应用" width="100%">
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white">
  <img alt="Tkinter" src="https://img.shields.io/badge/GUI-Tkinter-4B8BBE">
  <img alt="Tests" src="https://img.shields.io/badge/tests-pytest-0A9EDC">
  <img alt="Lint" src="https://img.shields.io/badge/lint-ruff-FCC21B">
  <img alt="License" src="https://img.shields.io/badge/license-MIT-green">
</p>

# Lobster Book（龙虾写书）

本地运行的 AI 写书桌面应用：输入书名、类型、规模与风格，自动规划全书弧线、生成章节目录、逐节流式写作，支持断点续写、并发队列、定时任务，并导出 PDF + TXT。

- **本地优先**：书稿、断点、配置都在自己的电脑上；模型请求只发往你配置的 OpenAI 兼容接口。
- **可控成本**：写作前显示请求数、输入/输出 token 粗估与参考价。
- **可交付**：纯 Python + Tkinter，无前端构建；测试离线运行，不依赖数据库、GPU 或网络。
- **不内置密钥**：新配置只从环境变量读取，不会写入磁盘；为兼容旧版本会读取本地旧 Key，并在下一次保存时从文件剔除。仓库不含任何真实 Key、手机号、客户数据或付费文档密码。

## 目录

- [功能](#功能)
- [流程](#流程)
- [环境要求](#环境要求)
- [安装](#安装)
- [配置](#配置)
  - [环境变量](#环境变量)
  - [MySQL 与广场演示（可选）](#mysql-与广场演示可选)
- [运行](#运行)
- [使用说明](#使用说明)
- [数据与隐私](#数据与隐私)
- [测试](#测试)
- [打包](#打包)
- [项目结构](#项目结构)
- [已知限制](#已知限制)
- [安全说明](#安全说明)
- [License](#license)

## 功能

| 模块 | 说明 |
| --- | --- |
| 自主写书 | 六种类型画像（商业/管理、个人成长、科技/AI、小说/故事、知识科普、投资理财），五种风格，五档规模（1 万～100 万字） |
| 全书规划 | 先生成全书弧线，再生成章/节标题；标题去重、结局约束、世界观注入 |
| 流式写作 | 逐节流式输出到预览区；停止时**不会**把半截章节写入书稿 |
| 断点续写 | 每节完成即原子写入 `~/.lobster_sessions`；停止、崩溃或关窗后可继续，并恢复书名/类型/风格/简介/规模/世界观 |
| 自动落盘 | 全部完成后保存为 Markdown 到数据目录 `books/`，再清理断点 |
| 导出 | PDF（封面风格、页面尺寸、水印、前言/后记）+ TXT，共用同一份正文 |
| 并发队列 | 多本书后台并行写作，队列页查看进度、停止、导出 |
| 定时任务 | 一句话解析为任务；支持每天、每周一至周日、仅一次；记录 `last_run` 防止重复触发 |
| 写作技能 / 灵魂 | 27 个可加载技能；用户灵魂追加到内置类型画像，对每本书生效 |
| 作品广场 | 示例数据驱动的阅读卡片；付费解锁需 MySQL，仓库不承诺真实支付 |

<p align="center">
  <img src="docs/flow.png" alt="从设定、大纲、分章写作到成书的流程图" width="100%">
</p>

## 环境要求

- Python **3.9+**（开发与 CI 覆盖 3.9 / 3.12）
- Tkinter（Windows/macOS 官方 Python 自带；Debian/Ubuntu 需 `sudo apt install python3-tk`）
- 可访问的 OpenAI 兼容接口与 **DEEPSEEK_API_KEY**（默认 `https://api.deepseek.com`）
- **MySQL 8（可选）**：仅广场付费演示需要；不配置也能写书、导出、跑测试
- 中文字体（PDF 导出需要；Windows/macOS 通常自带，Linux 可安装 Noto CJK）

主目标平台是 **Windows 10/11**。macOS/Linux 使用相同的 Tkinter 代码与跨平台字体查找，但本项目未在真实桌面环境做端到端点击测试。

## 安装

```bash
git clone "https://github.com/<owner>/<repo>.git" lobster-book
cd lobster-book

python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

`requirements.txt` 包含三个运行依赖：

- `fpdf2>=2.7,<3`（注意不是旧包 `fpdf`）
- `PyMySQL>=1.0,<2`
- `cryptography>=41`（MySQL 8 默认 `caching_sha2_password` 认证需要；没有它连接会失败）

开发依赖：

```bash
pip install -r requirements-dev.txt   # pytest + ruff
```

## 配置

### 环境变量

复制 `.env.example` 作为清单；应用**不会自动加载 `.env`**，请在启动前把变量导出到环境。

Windows PowerShell：

```powershell
$env:DEEPSEEK_API_KEY = "sk-..."
python lobster_book.py
```

Windows CMD：

```bat
set DEEPSEEK_API_KEY=sk-...
python lobster_book.py
```

macOS / Linux：

```bash
export DEEPSEEK_API_KEY="sk-..."
python lobster_book.py
```

| 变量 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `DEEPSEEK_API_KEY` | 写书时必填 | 无 | API Key；环境变量优先于本地旧配置，且永不落盘 |
| `LOBSTER_DB_HOST` | 否 | `127.0.0.1` | MySQL 主机 |
| `LOBSTER_DB_PORT` | 否 | `3306` | MySQL 端口；非法值会报明确配置错误 |
| `LOBSTER_DB_USER` | 否 | 空 | MySQL 用户；为空时视为未配置，隐藏付费入口 |
| `LOBSTER_DB_PASSWORD` | 否 | 空 | MySQL 密码 |
| `LOBSTER_DB_NAME` | 否 | `lobster_book` | 数据库名 |
| `LOBSTER_DB_CONNECT_TIMEOUT` | 否 | `8` | 连接超时秒数 |
| `LOBSTER_DATA_DIR` | 否 | `%APPDATA%/LobsterBook` 或 `~/.local/share/lobster-book` | `lobster_data.json` 与 `books/` 的位置 |
| `LOBSTER_SESSION_DIR` | 否 | `~/.lobster_sessions` | 断点存档目录 |
| `LOBSTER_PLAZA_FILE` | 否 | 仓库内 `plaza.json` | 广场数据文件；不存在时回退 `plaza.example.json` |
| `AUTHOR_NAME` | 否 | 空 | 导出对话框的默认作者 |
| `WECHAT_CONTACT` | 否 | 空 | 付费说明中的联系方式；为空时显示通用提示 |

设置页可以临时填写 API Key（仅本次运行有效）。重启后仍以 `DEEPSEEK_API_KEY` 为准。

### MySQL 与广场演示（可选）

不配置数据库时，写书、续写、导出、定时任务全部可用；广场只展示免费示例，付费条目显示「需配置数据库」标签并隐藏激活入口。

```bash
mysql -u root -p < schema.sql
```

然后设置 `LOBSTER_DB_*`。`schema.sql` 会创建 `lobster_book` 库与 `activation_codes` 表，并插入一条**仅用于演示**的激活码 `DEMO-CODE-0001`，部署前请删除或替换：

```sql
DELETE FROM activation_codes WHERE code = 'DEMO-CODE-0001';
```

MySQL 8 默认认证插件是 `caching_sha2_password`，因此 `requirements.txt` 包含
`cryptography`。如果使用 MariaDB 或改用 `mysql_native_password`，仍需自行确认账号认证方式；
连接失败时界面只显示安全文案，详细原因写入应用日志。

激活码消费使用单条 `UPDATE ... WHERE used=0` 判断 `rowcount`，并发下只有一个请求能成功；连接与游标在 `finally` 中关闭。付费墙只是演示，客户端持有数据库凭据时**无法真正防止绕过**，不要把真实收费业务建立在这套机制上。

广场数据：

```bash
cp plaza.example.json plaza.json   # 可选：改成自己的演示数据
```

`plaza.json` 已在 `.gitignore` 中，不会被提交。仓库自带的 `plaza.example.json` 不含真实链接、密码或付费内容。

## 运行

```bash
python lobster_book.py
```

或安装为命令行入口：

```bash
pip install -e .
lobster-book
```

启动后：

1. 在「设置」确认 Base URL（默认 `https://api.deepseek.com`）与模型名。
2. 在「写书」页填书名、类型、规模、风格；小说类型会先弹出「世界构建」。
3. 点「开始写书」；停止后可点「续写上次」。完成后正文自动保存到 `books/`。
4. 点「导出 PDF + TXT」选择封面与页面；前言/后记只在点击「AI 生成」时请求模型。

## 数据与隐私

| 内容 | 位置 | 是否提交 |
| --- | --- | --- |
| 配置（模型、任务、技能、灵魂、世界观） | `<数据目录>/lobster_data.json` | 否（`.gitignore`） |
| 成书 Markdown | `<数据目录>/books/<书名>_<jobid>.md`（重名自动编号，不覆盖旧书） | 否 |
| 断点存档 | `~/.lobster_sessions/<书名>.json` | 否 |
| 广场演示覆盖 | `plaza.json` | 否 |
| 环境变量 / API Key | 进程环境 | 否 |

- `lobster_data.json` 采用「临时文件 + `os.replace`」原子写入，并对并发写加锁；API Key 在写盘前被剔除。
- JSON 损坏或字段类型非法时，先备份为 `*.corrupt-<时间>.bak`（备份去除 api_key 等敏感键），再把清洗后的合法字段原子写回活动文件；没有合法字段时写入默认值，不会静默覆盖原文件。
- 停止写作时，未完成的当前节直接丢弃；已完成章节已 checkpoint，可续写。
- 关闭窗口时若有任务在写，会二次确认；退出前已完成章节已在断点中。

## 测试

测试不连数据库、不访问网络、不需要 GPU。纯逻辑测试不创建 GUI；`test_export_gui.py`、`test_resume_gui.py` 会创建真实 Tk 窗口，在无显示环境（例如 Ubuntu CI）自动 `skip`，Windows CI 会实际执行；`test_pdf_optional.py` 无中文字体时跳过。

```bash
python -m pytest tests -q
python -m ruff check .
python -m compileall -q lobster lobster_book.py
```

覆盖范围：

- `tests/test_config.py`：环境变量解析、HTTPS 校验、数据目录
- `tests/test_store.py`：API Key 不落盘、损坏备份、原子写入、世界观深合并
- `tests/test_sessions.py`：断点路径、读写、清理、坏档、续写元数据白名单校验
- `tests/test_llm.py`：假 `urlopen` 下的成功/401/429 重试/协议错误；流式完成、停止不回调 `on_done`、空响应
- `tests/test_db.py`：假连接下的激活码消费、并发 rowcount、异常关闭
- `tests/test_scheduler.py`：全周映射、单分钟去重、补跑、宽限、仅一次顺延、崩溃重试
- `tests/test_exporting.py`：Markdown 清理、页面推荐、TXT、目录层级、字体查找、成本估算
- `tests/test_prompts.py`：用户灵魂对内置类型生效、技能过滤、世界观范围、结局约束
- `tests/test_plaza.py`：示例数据无密码/真实链接、URL 过滤
- `tests/test_run_job.py`：空标题中止不保存、depth=3 结局约束、定时任务有断点时续写
- `tests/test_export_gui.py`：真实 Tk 对话框 + 导出线程，断言显式 `book_text` 不被 `self._book_text` 覆盖
- `tests/test_resume_gui.py`：重启后续写恢复 session 中的类型/风格/规模/简介/世界观
- `tests/test_jobs.py`：只清理成功队列任务，停止/失败任务保留
- `tests/test_packaging.py`：依赖声明包含 MySQL 8 认证所需的 `cryptography`
- `tests/test_smoke.py`：GUI 模块导入契约（无内置代理/设备 ID、导出参数显式传递）
- `tests/test_pdf_optional.py`：有中文字体时用 fpdf2 实际渲染 PDF，无字体时跳过

CI 见 `.github/workflows/ci.yml`：Ubuntu/Windows × Python 3.9/3.12，安装依赖后跑 ruff、compileall、pytest，并构建 wheel。

## 打包

数据目录使用 `%APPDATA%/LobsterBook`，不写程序安装目录，因此打包后放在 `Program Files` 也能运行。

PyInstaller（推荐，脚本会自动带上 `plaza.example.json` 与可选字体）：

```bash
pip install pyinstaller
python scripts/build.py
```

也可手动执行：

```bash
pyinstaller --noconfirm --windowed --name LobsterBook lobster_book.py
```

`scripts/build.py` 会在存在 `assets/icon.ico` 时自动加图标；图标不是运行必需项。

Nuitka：

```bash
pip install nuitka
python -m nuitka --standalone --onefile --enable-plugin=tk-inter \
  --windows-console-mode=disable --output-filename=LobsterBook.exe \
  lobster_book.py
```

打包时按需附带 `plaza.example.json` 与 `assets/fonts/`。详细字体说明见 [assets/fonts/README.md](assets/fonts/README.md)。

## 项目结构

```text
lobster-book/
├─ lobster_book.py          # Tkinter 界面与写作流程编排
├─ lobster/                 # 可测试的纯逻辑
│  ├─ config.py             # 环境变量、DB 配置、HTTPS 校验
│  ├─ store.py              # 原子 JSON、API Key 剔除、损坏备份
│  ├─ sessions.py           # 断点存档
│  ├─ llm.py                # OpenAI 兼容调用、错误分类、流式中止
│  ├─ db.py                 # 激活码原子消费
│  ├─ scheduler.py          # 定时规则、全周映射、last_run
│  ├─ exporting.py          # Markdown/TXT/页面推荐/字体/成本
│  ├─ prompts.py            # 类型画像 + 用户灵魂 + 技能
│  ├─ plaza.py              # 广场数据校验
│  └─ defaults.py           # 规模、类型、风格、技能
├─ tests/                   # pytest，离线
├─ schema.sql               # MySQL 激活码表
├─ plaza.example.json       # 无密钥的演示广场
├─ docs/hero.png            # 顶部横幅
├─ docs/flow.png            # 流程图
├─ .env.example
├─ requirements.txt / requirements-dev.txt
└─ .github/workflows/ci.yml
```

## 已知限制

- **Tkinter 桌面应用**：需要图形环境；无头服务器不能直接启动 GUI。测试除 Tk 导出/续写回归用例外不启动窗口，无显示环境会自动 skip。
- **定时任务**：应用必须在计划时间附近运行；首次运行有 10 分钟宽限，之后重启可补跑当天/当周错过的任务。不做后台常驻服务。定时任务使用 `书名__task_<id>` 独立断点；旧版没有 task_id 的同名 title-only 断点不会自动被定时任务接管，避免误写另一本书。
- **PDF 字体**：没有可用中文字体时只导出 TXT，并提示安装字体；不会用 Helvetica 输出中文导致乱码/异常。
- **付费墙是演示**：本地数据库凭据可被客户端绕过，未接入真实支付；`schema.sql` 的演示码需删除。
- **成本为粗估**：按 DeepSeek 价格与固定输入/输出 token 假设计算，实际以账单为准；使用其他模型时金额不适用。
- **长书耗时**：100 万字规模会产生上千次请求，请自行评估时间与费用。
- 未做端到端 GUI 自动化测试；`tests/` 覆盖纯逻辑、导入契约，以及 Tk 导出/续写回归（无显示环境自动 skip）。

## 安全说明

- 仓库不含 API Key、数据库密码、个人手机号、客户数据或付费文档密码。历史泄漏项已移除：内置 HTTP 代理、设备 ID 鉴权、硬编码付费密码、个人默认作者。
- 远程 Base URL 只允许 HTTPS；`http` 仅允许 `localhost` / `127.0.0.1` / `::1`。
- 损坏配置备份（`*.corrupt-*.bak`）可解析时剔除敏感键，不可解析时按文本脱敏（`api_key` / `device_id` / `proxy` / `sk-` 令牌等）。
- 401 会明确提示「API Key 无效或未配置」，不再伪装成「服务器连接异常」。
- 依赖与数据文件路径见 `.gitignore`；提交前建议执行：

```bash
git status --ignored
git grep -nE "sk-[A-Za-z0-9]{16,}|1[3-9][0-9]{9}"
```

## License

[MIT](LICENSE) © 2026 Lobster Book contributors

第三方组件：

- [fpdf2](https://github.com/py-pdf/fpdf2)（LGPL-2.1）
- [PyMySQL](https://github.com/PyMySQL/PyMySQL)（MIT）
- 可选 Noto Sans SC 字体（SIL Open Font License，需自行下载并附带其许可证）