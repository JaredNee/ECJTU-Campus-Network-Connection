# 打包成 Windows exe（准备工作）

> **当前状态：仅完成兼容性准备，尚未真正打包。**
> 本文档记录打包前必须知道的事项、已经做好的代码改动，以及将来执行的准确命令。

---

## 一、为什么可以打包

| 条件 | 情况 |
|---|---|
| 第三方依赖 | **零**。全部使用 Python 标准库（`tkinter` / `socket` / `urllib` / `ctypes` / `json`） |
| 动态导入 / 插件机制 | 无。所有模块都是静态 `import`，PyInstaller 能自动分析出来 |
| 随包只读资源 | `assets/mascot/*.png`（Claude 像素形象）必须随包；用户配置仍只由用户放在 exe 旁边 |
| Windows API 调用 | `ctypes` 调用 `advapi32.dll`（凭据管理器），属于系统 DLL，**不需要打包** |
| 管理员权限 | 不需要。因此打包时**绝对不要**加 `--uac-admin` |

结论：这是一个**很适合 PyInstaller** 的项目。

---

## 二、已经做好的兼容性改动

### 1. 数据目录不再用 `__file__` 推算

**问题**：PyInstaller 会把源码解压到一个临时目录（`sys._MEIPASS`），
此时 `__file__` 指向的是那里。如果继续拿它算"项目根目录"，
程序就会去临时目录里找 `local/portal.json` —— 用户放在 exe 旁边的配置**永远读不到**。

**修复**：新增 [`config.base_dir()`](../config.py)：

```python
def base_dir() -> str:
    if getattr(sys, "frozen", False):        # 打包后
        return os.path.dirname(os.path.abspath(sys.executable))   # → exe 所在目录
    return os.path.dirname(os.path.abspath(__file__))            # 源码模式 → 项目根目录
```

`core/portal.py`、`core/activity.py`、`core/autostart.py` 都已改用它。
**源码模式下返回值完全不变**，现有环境不受任何影响（有测试守着）。

### 2. 开机启动脚本适配 exe

打包后没有 `pythonw.exe` 和 `main.py` 了。现在 [`core/autostart.py`](../core/autostart.py)
会判断运行方式：

| 运行方式 | 生成的启动脚本最后一行 |
|---|---|
| 源码 | `start "" "<Python 安装目录>\pythonw.exe" "main.py" --background` |
| 打包后 | `start "" "<exe 所在目录>\ECJTUCampusNetworkConnection.exe" --background` |

> 上面两行里的 `<...>` 是占位说明，程序运行时会自动填入本机的真实路径。
> `--background` 让入口先走无 Tkinter 的后台预检；确认是配置的校园网后，才在同一个进程里
> 显示完整主界面并继续认证。手动双击 exe 时不带该参数，会直接显示完整界面。
> 旧版脚本里的 `--autostart` 会被入口兼容为后台预检，因此既有启动项也能获得新行为。

旧启动项迁移逻辑（`NetworkConnect.cmd` → 正式名称）**在两种方式下都继续有效**。

### 3. 随包只读素材（Claude 像素形象）

Claude 像素形象与用户配置分开存放：

* 素材位置：项目根目录 `assets/mascot/`，含透明静帧、`motion.json` 与 `motion/*.png` 帧序列，完全离线读取；
* 源码运行：`config.resource_dir()` 返回项目下的 `assets/`；
* 打包运行：同一函数返回 `sys._MEIPASS/assets/`（PyInstaller onefile 的解包目录）；
* 加载代码：`ui/mascot.py`，静态品牌图与右下角 `AnimatedMascot` 都只用 Tk
  `PhotoImage.zoom()` / `subsample()` 做最近邻缩放，不依赖 Pillow、网络或当前工作目录；
* 动画定时器只有一个 Tk `after`；窗口最小化/不可见/关闭时取消，减少动态效果时停在
  清单指定的 `still` 静态帧，不启动定时器；
* 用户配置：仍然只由 `config.base_dir()` 查找 exe 旁边的 `local/portal.json`，不会混进只读素材目录。

PyInstaller 构建时必须用 `--add-data "assets;assets"` 带上整个目录（含帧 PNG 与
`motion.json`）。素材或动画缺失时界面会退回静态图 / 省略装饰，不影响检测、认证或退出。

---

## 三、将来打包的准确命令

先安装 PyInstaller（**这一步还没做**）：

```bat
python -m pip install pyinstaller
```

然后在项目根目录执行：

```bat
python -m PyInstaller ^
  --noconfirm ^
  --clean ^
  --onefile ^
  --windowed ^
  --name "ECJTUCampusNetworkConnection" ^
  --add-data "assets;assets" ^
  --exclude-module pytest ^
  --exclude-module unittest ^
  main.py
```

参数解释：

| 参数 | 作用 |
|---|---|
| `--onefile` | 打成单个 exe，便于分发（启动稍慢，会先解压到临时目录） |
| `--windowed` | **GUI 程序必须加**。不加会附带一个黑色控制台窗口 |
| `--name` | 输出的 exe 文件名 |
| `--add-data "assets;assets"` | 把离线 Claude 像素素材放入 exe 的只读解包目录 |
| `--exclude-module` | 排除测试相关模块，减小体积 |
| （不要加 `--uac-admin`） | 程序不需要管理员权限，加了反而每次启动都弹 UAC |

产物在 `dist\ECJTUCampusNetworkConnection.exe`。

> 如果想要更快的启动速度，可以改用 `--onedir`（生成一个文件夹）。
> 代价是分发时要整个文件夹一起给用户。

---

## 四、★ 不要把敏感信息打包进去 ★

打包时**以 `main.py` 为入口**，PyInstaller 会自动分析依赖，把 `core/`、`ui/` 收进去；
只额外用 `--add-data "assets;assets"` 加入只读视觉素材。

除 `assets/` 外，**绝对不要**用 `--add-data` 把下面这些塞进去：

| 不要打包 | 原因 |
|---|---|
| `local/portal.json` | 含你学校的真实门户地址与认证参数 |
| `local/activity.log` | 含你的 IP、网关等网络信息 |
| `docs/screenshot.png` | 本机实拍截图，含真实网络信息 |
| 任何凭据文件 | 账号密码在 Windows 凭据管理器里，本来就不该进 exe |

打包完成后建议在**本地**自查一遍，确认 exe 里没有混入你私有的门户地址：

```bat
:: 把尖括号内容替换成本地门户地址中的一段专属文本（只在本地执行）
findstr /C:"<你本地门户地址中的专属片段>" "dist\ECJTUCampusNetworkConnection.exe"
```

正常情况下**不应该有任何输出**。公开源码、测试和文档都不包含
私有门户地址、字段名或 `local/portal.json`；这些专属值只留在本地。

---

## 五、打包后的目录形态

```
某个文件夹\
├── ECJTUCampusNetworkConnection.exe   ← 双击运行
├── local\                             ← 用户配置与日志（不在 exe 里）
│   ├── portal.json                    ← 用户自己创建（可参考 portal.example.json）
│   └── activity.log                   ← 运行时自动生成
└── local\portal.example.json          ← 建议一起分发，给用户做模板
```

关键点：

* `local/` 必须放在 **exe 旁边**（`config.base_dir()` 就是按这个找的）
* `assets/` 已打进 exe，不需要在 exe 旁边复制；不要把它和用户配置混在一起
* 用户**不需要安装 Python**，exe 自带运行时
* 用户**不需要改任何源码** —— 所有配置都通过图形界面完成：
  「账号设置」保存凭据、开关自动登录、勾选开机自启

---

## 六、打包后需要实测的清单

打包**不会**改变这些功能的行为，但因为运行环境变了，建议逐项实测：

| 要测的 | 怎么测 | 预期 |
|---|---|---|
| 窗口能打开 | 双击 exe | 出现主窗口，标题为 `ECJTU Campus Network Connection` |
| 配置定位 | 在 exe 旁边建 `local\portal.json` | 点「打开校园网认证页」用的是配置里的地址 |
| 日志定位 | 点一次「检测网络」 | exe 旁边出现 `local\activity.log` |
| 凭据管理器 | 「账号设置」保存一次凭据 | 凭据管理器里出现 `NetworkConnect/CampusPortal` |
| 开机自启 | 勾选后查看 `shell:startup` | 生成 `ECJTU-Campus-Network-Connection.cmd`，内容指向 exe |
| 旧启动项迁移 | 先放一个旧的 `NetworkConnect.cmd` 进去再启动 | 被自动换成新名字，不会启动两次 |
| 不需要管理员 | 全程不出现 UAC 弹窗 | 符合预期 |
| 无 Python 环境 | 在没装 Python 的机器上跑 | 正常运行 |
| Claude 像素形象 | 等待空闲眨眼、点「检测网络」、观察右下角 5 个状态并展开诊断 | 顶部静态品牌 + 右下角动态 Claude 两处正常；切换尺寸不错位，最小化暂停，减少动态效果时静态帧 |

---

## 七、已知的取舍

| 事项 | 说明 |
|---|---|
| 首次启动稍慢 | `--onefile` 需要先把内容解压到临时目录，通常 1～3 秒 |
| 杀毒软件误报 | PyInstaller 打包的程序偶尔会被国产杀软误判，必要时做代码签名或加白名单 |
| exe 体积 | 大约 10～15 MB（含 Tcl/Tk 运行时） |
| 换电脑要重存凭据 | Windows 凭据管理器按用户隔离，这是系统设计 |
