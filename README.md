# ECJTU Campus Network Connection

**作者：倪迦南（Jared Nee）** · 当前版本：`0.1.0`

> A lightweight Windows campus-network connection assistant with config-driven detection,
> optional saved-credential login, silent startup and a warm, minimalist pixel-art UI.

一款面向 Windows 的校园网连接辅助工具：检查本机网络、识别配置的校园网门户，
在需要且已获授权时使用 Windows 凭据管理器中的账号完成一次登录，并复查网络结果。
它不修改系统网络设置，只需要普通用户权限，运行时不需要第三方 Python 包。

> 本项目是个人开源工具，不是学校官方软件，也与 Anthropic 没有关联或背书。
> 是否允许在特定学校使用、公开或分发相关实现，请先确认该校规定。

![新版主界面截图](docs/screenshot-main.png)

> 所有截图、动画预览和测试样本都使用 `192.0.2.x` 等文档专用地址或虚构数据。

## 功能特点

- **网络检测**：读取本机网卡 / IP / 默认网关，并检查 DNS、TCP、HTTP(S) 网页访问。
- **校园网环境识别**：按本机 `local/portal.json` 的专属标记和可选网关 / 网段指纹确认；
  仅凭“需要登录”、普通登录页或能访问内网不会被当成校园网。
- **自动认证（可选）**：确认是配置的校园网后，从 Windows 凭据管理器取凭据提交一次登录，
  并继续复查是否真正联网。每次运行最多提交一次，不自动重试错误密码。
- **安全闸门**：凭据只发给配置白名单中的主机；密码不写日志、不进异常信息；不读取真实密码。
- **开机静默预检**：`--background` 先在无 Tk 窗口的后台确认环境；是校园网才显示完整主界面，
  其他 Wi-Fi / 手机热点 / 证据不足时安静退出。手动运行始终显示完整界面。
- **Claude 风格界面**：暖米白底、陶土橙强调色、小状态圆点、可折叠网络诊断与集中设置页面。
- **本地像素动画**：右下角 Claude 随状态切换空闲 / 检测 / 连接 / 成功 / 等待动作；
  完全离线，可按 Windows 的减少动画设置切换成静态帧。
- **离线可复现**：素材、测试和工具都在仓库内；不依赖网络字体、CDN 或遥测服务。

## 界面与 Claude 像素动画

主界面只保留两个 Claude：顶部品牌区的静态小形象和主内容右下角的动态形象。

![展开网络诊断后的界面](docs/screenshot-diagnostics.png)

右下角按状态切换本地帧动画：

| 状态 | 动作 | 循环 |
|---|---|---|
| 空闲 `idle` | 安静站立，约每 5 秒短暂眨眼 | 循环 |
| 正在检测 `detecting` | 小幅忙碌跳步 | 循环 |
| 正在连接 `connecting` | 专注看原创小笔记本，屏幕光标闪烁 | 循环 |
| 连接成功 `success` | 开心弯眼、轻跳与两颗像素星光 | 一次性，随后回 `idle` |
| 等待网络 `waiting` | 半垂眼、缓慢呼吸 | 循环 |

动画预览（GIF，按清单中的实际帧时长循环展示一轮）：

![右下角 Claude 本地帧动画预览](docs/animation-preview.gif)

- 20 张离线透明 PNG 帧，逐帧毫秒在 [assets/mascot/motion.json](assets/mascot/motion.json)；
- 最近邻缩放，边缘保持硬像素；详细帧序见 [动画帧序图](docs/animation-storyboard.png)；
- 只有一个 `after` 定时器，启动只加载空闲帧；最小化、不可见或关闭窗口时暂停并取消定时器；
- 减少动态效果默认跟随 Windows 设置，也可在启动前设置 `ECJTU_REDUCE_MOTION=1`；
- 素材来源与许可边界见 [assets/mascot/README.md](assets/mascot/README.md) 和
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 工作原理概述

1. 读取本机网络信息（IP、网关、掩码、网卡类型等），仅在本机使用。
2. 分层检测：DNS 解析、TCP 连通性、HTTP 探测点响应与 HTTPS 校验。
3. 如果返回了门户特征，再请求本机配置中的校园门户，按 `portal_markers` /
   `authenticated_markers` 和可选的网关 / 网段配置判断校园网身份。
4. 确认是配置的校园网且需要认证时，按图形界面 / 后台预检的规则走同一个认证工作流：
   校验目标主机 → 复查是否已认证 → 最多提交一次 → 再检测确认已联网。
5. 后台模式 `--background` 在确认前不创建 Tkinter 窗口；确认后把报告交给同一进程的 GUI。
   自动登录仍由 GUI 原有闸门执行，后台与界面不会各提交一次。

**边界**：程序不会绕过学校的认证流程，也不提供通用认证服务器的“破解”或默认参数。
所有门户地址、字段名、参数名与固定参数都来自使用者自己在本地填写的配置。

## 运行环境

- Windows 10 / 11（认证辅助只面向 Windows）
- Python 3.8 或更高版本，建议从 python.org 安装并勾选 Tk 组件和 PATH
- **运行时无第三方依赖**：只用标准库（Tkinter、urllib、ctypes 等）
- 不需要管理员权限
- 开发工具 `tools/generate_mascot_motion.py`、`tools/render_mascot_preview.py` 可选依赖 Pillow，
  普通运行和测试不需要 Pillow

## 安装方法

克隆本仓库到任意本地目录（仓库地址以 GitHub 页面为准），进入目录后：

```bat
python main.py
```

也可以双击 `run.bat`。脚本会切到它所在目录再运行，所以可以在任意位置启动。

可选环境：

```bat
python -m pip install -r requirements.txt
```

运行时的 `requirements.txt` 只包含说明注释，没有第三方包。首次运行前建议先配置
本地门户信息（见下文）；未配置时仍可启动界面、读取本机信息和执行通用连通性检测。

## 配置方法

### 1. 创建本地配置

公开仓库**不包含**真实门户配置。把占位模板复制成自己的本地配置：

```bat
copy local\portal.example.json local\portal.json
```

然后编辑 `local\portal.json`，把 `EXAMPLE_…` 地址、标记、字段名和参数全部改成
你自己学校门户的实际值。模板只演示结构，**不是可用的通用配置**。

> `local/portal.json` 已被 `.gitignore` 排除，绝不要用 `git add -f` 加入它，
> 也不要把填好的配置贴到 issue、截图或聊天记录里。

### 2. 主要字段

| 字段 | 说明 |
|---|---|
| `portal_url` | 校园网认证页面地址 |
| `portal_markers` | 只有本校登录页才出现的文字 / 页面标记 |
| `authenticated_markers` | 只有已登录页面才出现的标记 |
| `allowed_hosts` | 允许在打开 / 识别门户时使用的主机 |
| `campus_gateways` / `campus_subnets` | 可选：可信校园网网关 / CIDR 网段，用于补充身份核对 |
| `auto_open_portal` | 需要认证时是否自动打开认证页面，默认开启 |
| `auto_login` | 需要认证时是否自动登录，默认关闭 |
| `login` | 门户表单登录所需的接口和参数，全部由配置驱动 |

`login` 支持 `url`、`method`、`portal_page`、`client_ip_vars`、`username_field`、
`password_field`、`username_prefix` / `username_suffix`、`allow_hosts`、`query`、`form`、
`success_markers`、`failure_markers` 等字段。**不同学校的认证产品与参数完全不同**，
本项目不猜参数，也不对任何真实学校提供默认值；请按你自己的门户请求填写。

完整的占位结构见 [local/portal.example.json](local/portal.example.json)。
获取实际参数的方法：在浏览器中打开本校认证页面，查看开发者工具（F12 → Network）
里自己发起的一次登录请求，再只在本地记录需要的字段。不要公开或上传自己的配置。

### 3. 保存账号与凭据

- 点击 **账号设置**，输入账号 / 密码并确认保存到 **Windows 凭据管理器**。
- 凭据管理器条目名为 `NetworkConnect/CampusPortal`，只属于当前 Windows 用户。
- 密码不写入任何项目文件、不写日志，也不会被测试或程序打印。
- 勾选自动登录前请确认这是你获准使用的账号与设备；自动登录默认关闭。
- 可随时在「账号设置」删除凭据，或在 Windows 凭据管理器中删除。

## 使用说明

- **检测网络**：执行完整检测；界面实时更新状态，折叠区可展开查看每一步的结果与耗时。
- **打开认证页面**：用默认浏览器打开按本地配置解析出的认证页面，不代填表单。
- **账号设置**：保存 / 删除凭据、开关自动登录、管理自动打开认证页面。
- **设置（右上角）**：开机自启动、自动登录、自动打开认证页面、账号、使用说明、版本与退出。
- **网络诊断**：默认折叠；展开后显示每一步的状态、结果、耗时和窗口自适应。
- **退出**：状态栏右侧的小文字按钮，或窗口右上角关闭按钮。

### 开机自启动

在「设置」里打开 **开机自动启动**。程序会在当前用户的 Windows 启动文件夹中写入一个
用户级脚本（不需要管理员权限，不写注册表、不建计划任务）：

- 用 `pythonw.exe` 启动，不出现 Python 控制台；源码模式参数为 `--background`；
- 后台先预检：确认是配置的校园网（包括已联网的校园网）才显示完整主界面；
  需要认证时再由界面按原有闸门执行自动登录；
- 家里 Wi-Fi / 手机热点 / 其他网络：不显示窗口、不弹窗、不认证，静默结束；
- 网络暂未就绪：按既有退避序列重试；达到上限仍无法确认则静默结束；
- 证据不足：不贸然认证，也不会仅因外网不通就认定是校园网；
- 手动双击 `run.bat` 或执行 `python main.py` 始终显示完整界面，不经过后台预检。

Windows 启动文件夹位置和 exe 打包后的启动方式见 [docs/PACKAGING.md](docs/PACKAGING.md)。

## 项目目录

```text
ECJTU-Campus-Network-Connection/
├── assets/
│   └── mascot/                 # 透明静态形象、motion.json、motion/*.png 帧
├── core/                       # 网络检测、门户识别、认证、凭据、自启动
├── docs/                       # 截图、动画预览、打包说明
├── local/
│   └── portal.example.json     # 只含占位符的公开配置模板
├── tests/
│   └── self_test.py            # 离线为主的自检套件
├── tools/                      # 开发时生成动画帧 / 预览图的脚本
├── ui/                         # Tkinter 主界面、设置、账号窗口、动画播放器
├── config.py                   # 通用常量与资源 / 数据目录解析
├── main.py                     # 手动入口与 --background 后台入口
├── run.bat                     # Windows 双击启动脚本
├── requirements.txt            # 运行时依赖（无第三方包）
├── LICENSE                     # MIT（仅覆盖原创代码与文档，详见许可范围）
├── THIRD_PARTY_NOTICES.md      # 第三方参考与角色素材权利说明
├── CHANGELOG.md
└── README.md
```

运行数据默认保存在本地 `local/`（被忽略）：`portal.json`、`activity.log`；
不需要也不应该提交这些文件。后续 EXE 打包见 [docs/PACKAGING.md](docs/PACKAGING.md)。

## 测试

在项目目录运行：

```bat
python tests\self_test.py
```

当前版本在保留本地私有配置的维护环境自检共 **530 项**（干净克隆没有私有配置时为
525 项），覆盖网络探测与各类模拟场景、校园网身份判定、后台预检 / 交接、
认证安全闸门、凭据（假 API）、界面与设置、Claude 静态 / 帧动画 / 最小化 / 减少动态效果、
资源离线加载和打包路径模拟。认证与网络请求使用 mock / 假门户 / 假凭据，**不会向真实
校园网发送登录请求，也不会读取或修改真实密码**。少数测试会读取本机只读网络信息
（例如 `ipconfig`）用于解析验证；这属于本机信息，不会写入仓库。

干净克隆即使没有 `local/portal.json` 也应能运行测试；存在私有配置时只会额外做
无输出的结构完整性检查。测试输出不应作为公开日志粘贴。

## 常见问题

**检测结果显示“需要登录认证”**
点击界面里的「打开认证页面」，在浏览器中手动完成登录，再按「检测网络」。也可以在
「账号设置」中开启自动登录（默认关闭）。

**提示找不到本地配置 / 没有登录参数**
确认存在 `local/portal.json`（不是 `portal.json.txt`），且根据本校园门户填好了
`portal_url` 与 `login.*`。公开模板的占位符不会生效于真实学校。

**自动登录失败会反复尝试吗**
不会。每次运行最多提交一次；失败后本次不再自动重试，状态栏会说明环节。
可手动打开认证页面或检查账号配置；请勿通过频繁重试触发学校的账号保护。

**需要管理员权限吗？会改系统网络设置吗**
不需要，也不会改网络设置。本程序只读取网络信息、执行连通性检测，并在你确认后
写入用户启动项（可选）和 Windows 凭据（可选）。不会修改 hosts、DNS、代理或网卡。

**为什么检测较慢 / 会不会卡界面**
正常网络约 1 秒完成；异常时有分步与总预算超时（最长约 20 秒）。检测在后台线程运行，
界面可正常响应、关闭和重试。自动重试由界面定时器调度，不阻塞主线程。

**为什么看不到 Wi-Fi 名称**
部分系统需要管理员权限才能查询 SSID。本程序坚持不请求管理员权限，因此只显示
网络类型 / 适配器信息。

**如何停止自动启动 / 自动登录 / 删除凭据**
在「设置」关闭「开机自动启动」和自动连接开关；在「账号设置」删除已保存凭据。
也可以在 Windows 凭据管理器中删除 `NetworkConnect/CampusPortal`。

**换了 Windows 用户或电脑还能自动登录吗**
不能直接使用。Windows 凭据按用户隔离，请在新用户或电脑上重新保存一次。

**动画能关掉吗 / 会影响检测吗**
可以：Windows 设置中关闭动画效果，或启动前设置 `ECJTU_REDUCE_MOTION=1`。
减少动态效果时只显示静态帧，不启动帧定时器。动画不使用网络，也只在主线程用
单个 `after` 定时器换帧，不参与检测 / 认证线程。

## 隐私与安全说明

- **不收集遥测**：程序没有账号体系、统计 SDK 或上传接口；所有界面素材都在本地。
- **网络请求范围**：只访问 `config.py` 中公开的通用连通性探测地址、你配置的校园门户 /
  认证接口，以及点击认证页面时调用的系统默认浏览器。不会把密码发到配置白名单以外的地址。
- **凭据保护**：账号密码存储在 Windows 凭据管理器（`NetworkConnect/CampusPortal`）；
  不写文件、不写日志、不进错误信息。界面只显示已保存状态和账号名。
- **本地配置**：`local/portal.json` 通常包含学校门户地址、专属标记与表单参数，已被
  `.gitignore` 排除；`local/activity.log`、真实本机截图（`docs/screenshot.png`）同样不提交。
- **公开示例安全**：`local/portal.example.json` 的所有地址使用 RFC 5737 的 `192.0.2.0/24`
  文档网段，字段名 / 参数名使用 `EXAMPLE_…` 占位符，不含真实学校参数。
- **最小权限**：不提权、不写注册表、不建服务；开机脚本位于当前用户启动文件夹，可随时删除。
- **测试隔离**：测试使用 mock 网络、假门户、假凭据 API；不要用真实账号跑测试或提交日志。
- **角色素材**：Claude 像素形象来自用户提供的参考图并只做离线简化编辑；权利声明和
  不包含第三方动画素材的说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

发现问题请优先在仓库 Issue 中用**脱敏后的最小复现**描述（不要贴真实 IP、门户地址、
账号、Cookie、密码或完整 `local/portal.json`）。涉及凭据 / 验证码 / 安全的日志请先打码。

## 许可证

本项目原创代码与原创文档采用 [MIT License](LICENSE)。

> MIT **不覆盖** `assets/mascot/` 及截图 / 动画预览中包含的 Claude 像素角色形象：
> 这些图像是用户提供图片基础上的简化编辑，Claude / Clawd 角色与相关商标的权利归
> Anthropic 所有；本项目不声称拥有这些权利，也未获得 Anthropic 的官方授权或背书。
> 详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。如未来公开分发时无法确认
> 角色素材授权，请先移除该形象 / 相关预览，或取得权利人许可。

---

## 免责声明

本项目是个人、非官方的校园网连接辅助工具，与华东交通大学及 Anthropic 没有官方关联，
未获其赞助或背书。认证相关配置由使用者自行提供，项目不提供任何真实学校的默认配置，
也不保证适用于所有校园网或所有 Windows 版本。请自行确认学校的使用规定与相关法律，
仅在本校允许的设备 / 账号上使用。因使用或配置不当造成的网络、账号或合规责任，
由使用者自行承担。软件按“现状”提供，不附带任何明示或默示担保。

参考设计思路的非官方 DSH 主题插件：<https://github.com/Nwflower/dsh-claude-style>。
本项目**没有**复制或打包其中的 Clawd 帧图、字体、代码；许可说明见
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
