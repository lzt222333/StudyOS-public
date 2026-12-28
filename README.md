# StudyOS

个人学习工具的独立源码快照。Android 端可以离线整理课程资料，通过 FastAPI 在课程内进行文字和图片问答。另有一个可选的本地 Streamlit 界面。运行数据由使用者在本机产生。

## 先用合成数据体验

以下命令从项目根目录运行。使用 Python 3.12，建议先建虚拟环境。

```sh
python -m venv .venv
# Linux 或 macOS
. .venv/bin/activate
# Windows PowerShell 改用 .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m scripts.mobile_demo
```

演示只监听电脑的回环地址，终端会显示临时端口和访问 Token。固定答复仅验证问答和图片流转，不识图。输入 `r` 重启并保留本次演示数据，输入 `q` 正常退出并清除临时后端数据。Android 本机导入的资料独立保存。请勿分享终端截图。

### Windows 只试用 USB 演示

在项目根目录打开 PowerShell。需要 Python 3.12 和 PATH 中的 Android SDK Platform-Tools。无需激活脚本，也不用改执行策略。仅连接一台已授权的 USB 测试设备，以下命令逐条执行，报错时停止。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-demo.txt
.\.venv\Scripts\python.exe -X utf8 -m scripts.mobile_demo --check-usb
.\.venv\Scripts\python.exe -m scripts.mobile_demo --port 18765
```

预检只查询状态。服务启动后保留窗口，在另一个窗口执行 `adb -d reverse --no-rebind tcp:18765 tcp:18765`。若已有映射或端口被占用，保留原服务和映射。成功后在试用版设置填写 `http://127.0.0.1:18765` 和终端里的临时 Token。请直接在终端启动服务，重定向输出时不会显示 Token。结束时先用 `adb -d reverse --list` 确认仍是本次映射，仅移除自己成功创建的映射 `adb -d reverse --remove tcp:18765`，再输入 `q` 退出。

## 构建 Android

使用 JDK 17 或兼容版本、Android SDK 36 和官方 Gradle 9.6.0。请核对 [Gradle 官方分发校验值](https://gradle.org/release-checksums/)。本快照不包含 Wrapper 脚本、JAR、预编译安装包或签名。设置 ANDROID_HOME 后可以直接构建，或在 android 目录运行 `gradle wrapper --gradle-version 9.6.0 --distribution-type bin` 自行生成 Wrapper。

```sh
cd android
gradle -PstudyosPreview=true testDebugUnitTest assembleDebug
```

独立试用构建使用 `gradle -PstudyosPublicTrial=true testDebugUnitTest assembleDebug`，不要同时传入预览参数。桌面名称为「StudyOS 公开试用」，应用 ID 为 `com.studyos.android.minimal.publictrial`。默认构建及原预览 ID 不变。两个应用的本机设置和资料独立，不迁移旧数据。若连接同一个后端，仍可能看到同一份服务器历史。请使用合成资料和独立演示服务。后续试用包的临时签名可能不同，不能保证覆盖安装。遇到签名冲突请保留原安装，不要卸载或清数据。

调试 APK 在 `android/app/build/outputs/apk/debug/`。请使用干净的测试设备，不要为换装而删除已有资料。安装后打开「课程」，选「电路基础」，用「＋ 添加」导入自备的测试 PNG 或 JPEG。单张提问图片不超过 5 MiB。

如需连接演示，用 Android Studio 模拟器的调试版，在设置输入 `http://10.0.2.2:PORT` 和控制台显示的 Token，将 PORT 换成实际端口。点击板书旁的「提问」，输入问题并手动发送。回到首页，点「继续学习」可返回课程对话。USB 设备可先运行 `python -m scripts.mobile_demo --check-usb` 做只读检查。请勿将演示端口暴露到局域网或公网。

## 可选本地服务

在已激活的虚拟环境内运行以下命令初始化空数据库。访问令牌应通过本机安全环境配置注入 STUDYOS_API_TOKEN，至少 32 个随机 ASCII 字符。

```sh
python -c "from studyos.database.session import engine, init_database; init_database(engine)"
python -m uvicorn studyos.api.app:load_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

此命令关闭 Uvicorn 访问日志，避免把路径和查询参数中的学习内容写入日志。已有部署和反向代理需要分别检查访问日志配置。请勿在 URL 中传递令牌。

API 使用 Bearer 令牌。模型配置可选。启用前请确认允许向提供商发送问题、图片和相关上下文。仅在后端设置 STUDYOS_AI_PROVIDER、STUDYOS_AI_MODEL 和对应的 OPENAI_API_KEY 或 DEEPSEEK_API_KEY。支持的图片能力取决于适配器与模型。不要把密钥写入仓库、日志或 Android 客户端。非本机访问需自行配置可信 HTTPS。这个个人工具不提供多用户隔离。

如需本地管理界面，运行 `python -m studyos.ui.remote_auth` 设置独立密码，再运行 `python -m streamlit run studyos/ui/app.py --server.address 127.0.0.1`。不要提交运行时产生的本机配置、数据、附件和日志。

## 验证和分发

在空白环境中运行 `python -m pytest -q`。测试使用合成数据和模拟响应。在 Linux 上安装 JDK 17、Android SDK Platform 36、Build-Tools 36.0.0、curl 和 unzip，设置 ANDROID_HOME 后，在仓库根目录运行 `bash scripts/check_android.sh`。脚本校验官方 Gradle 下载，运行 Android JVM 单测、构建预览调试包并打印 APK 和签名证书的 SHA-256。它不启动模拟器，也不验证真机。

在 GitHub Actions 中选择 Manual source smoke，手动选择包含脚本的分支运行。勾选 Windows USB 演示检查时，仅运行 Windows 上的命令替身和本机服务测试，不构建 APK。未勾选时执行以下流程。工作流检查 Python 语法和 Android XML，并在标准 Linux 环境运行同一脚本。随后在一次性 Android 14 模拟器上连接仅监听本机的演示后端，导入合成 PNG，手动发送后强停并重开应用，从首页继续原课程追问。使用公开源码预览包代理旧 ID，核对独立试用版安装后代理的资料与会话。验证通过后只保留独立试用调试 APK 一天，不上传密钥、界面转储或数据库。可用 `python -m scripts.preview_smoke --api-only` 单独检查模拟服务，不涉及设备。临时调试签名可能每次不同，请保留旧安装和资料。

此快照不附带项目许可证。依赖项由各自的许可证约束。安装依赖、构建 Android 或使用外部模型前请分别核对相应条款和成本。

### 首页失败追问（公开试用调试版）

连接成功且有待恢复的首页文字追问时，首页才显示「继续上次对话」。点击只读取原会话。已保存的回答直接显示，未确认的追问须点「重试上一条消息」才发送。可点「放弃重试」移除本地记录。若服务器暂时不可用，保留记录，待恢复连接后再试。

仅保留一个加密的待恢复追问，不保存图片。切换服务器或凭据并成功连接后清理旧记录。若原会话已归入课程、归属不明确或最近一页历史不足以核对原问题，应用不会按时间或文字猜测会话。读取历史前后各检查一次归属，不能保证之后归属不再改变。

本机可运行 `python -m scripts.retry_smoke --trial --api-only` 检查合成服务和网关。此命令不验证 Android 界面、强停恢复或 Keystore，这些仍需在设备上验收。

### 公开试用版的系统备份

仅从本次改动起用 `-PstudyosPublicTrial=true` 新建的 debug 包关闭 Android 自动备份。Android 8–11 使用旧版排除规则，Android 12 起分别排除云备份和设备迁移。范围包括课件、会话缓存、最近课程、服务器地址和加密凭据。换机或重装时不要依赖系统恢复，请另行保留课件原件。设备厂商的迁移工具可能有不同处理方式。

这不删除本机资料、已存在的备份或服务器记录，也不改变主动发送、分享或同步。旧 APK、默认构建和其他预览不变。可在仓库根目录运行 `python3 scripts/check_trial_privacy.py` 检查源文件，或在 Linux Android 构建环境运行 `bash scripts/check_android.sh --privacy` 检查合并清单和单元测试。

### 可选的本地试用签名（Linux）

只适用于从首次安装起就使用同一把自管调试密钥的 publictrial。已交付的临时签名 APK 不能用新密钥覆盖，请保留原安装和数据。无需现在操作。默认构建不读取这把密钥。

如将来选择此方式，使用仓库外专用的单密钥 PKCS12 文件，别名为 `trial`，自行保管密钥与口令。不要使用生产密钥，不要把口令写入命令、配置或日志。按上面的 SDK、JDK 和 Gradle 要求，在仓库根目录执行以下示例，按提示输入口令。输出目录须支持硬链接。

```bash
(cd android && gradle -PstudyosPublicTrial=true -PtrialVersionCode=3 :app:assembleDebug)
bash scripts/sign_local_trial.sh "$HOME/trial.p12" 3 "$HOME/trial-3.apk"
```

仅使用仓库外的输出包。下次递增两处版本号和输出文件名，核对证书 SHA-256 与首次记录一致，再在同一授权测试设备上覆盖安装。签名不符、密钥丢失或安装失败时停止，保留原安装和资料。本流程不提供数据迁移或正式发布签名。

### 可选的本地试用签名（Windows PowerShell 5.1）

仅供未来首次使用自管密钥的独立试用版。保留已有临时签名安装及资料，新密钥不能覆盖它。使用 Python 3.12、JDK 21、Android SDK 36、Build-Tools 36.0.0 和上文的 Gradle，设置 ANDROID_HOME。将专用单密钥 PKCS12（别名 trial）及其备份保存在仓库外的私有位置，口令单独保管。勿使用正式密钥或上传密钥。首次通过 keytool 独立核对并保存证书 SHA-256，以后沿用该记录。不要把口令写入命令、文件或日志。

在仓库根目录的交互式控制台执行，按提示输入口令。输出须为支持硬链接的本地目录中的新文件。示例中的路径和指纹请替换为自行保管的值。

```powershell
$key = Join-Path $HOME '试用 签名\trial.p12'
keytool -list -v -keystore $key -alias trial
$pin = Read-Host '已核验的证书 SHA-256'
gradle -p android '-PstudyosPublicTrial=true' '-PtrialVersionCode=3' :app:assembleDebug
if ($LASTEXITCODE -ne 0) { throw '构建失败' }
python scripts/sign_local_trial.py 'android\app\build\outputs\apk\debug\app-debug.apk' $key 3 (Join-Path $HOME '试用 3.apk') $pin
if ($LASTEXITCODE -ne 0) { throw '签名失败' }
```

下次递增构建参数、签署版本号和输出文件名。工具核验 publictrial 调试包、版本号及签名指纹，不覆盖原文件。指纹不符时停止，不卸载或清数据。手动工作流 Windows signing only 使用一次性密钥和合成 APK，不上传产物。
