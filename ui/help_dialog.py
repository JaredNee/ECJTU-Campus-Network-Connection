# -*- coding: utf-8 -*-
"""
help_dialog.py —— "使用说明"弹窗
==================================

用 Toplevel 创建一个独立的小窗口（Toplevel 就是"子窗口"的意思）。
要点：
    * transient(master) —— 声明它是主窗口的子窗口，会跟着主窗口一起最小化
    * grab_set()        —— 变成"模态窗口"：不关掉它，就不能操作主窗口
    * 用只读的 Text 控件显示内容，支持滚动条，内容再长也不怕
"""

import tkinter as tk

from ui import theme

# ============================================================
# 说明文档正文
# ============================================================
# 约定：# 开头是一级标题，## 开头是二级标题，其他都是正文
HELP_CONTENT = """# ECJTU Campus Network Connection 使用说明

作者：倪迦南（Jared Nee）

## 一、这个程序能做什么
它会自动读取你电脑当前的网络状态，并用「分层检测」的方式判断网络是否正常：
本机网卡 → 默认网关 → 域名解析 → 外网连通性 → 网页访问。
一层层查下来，哪一层出问题，就针对性地给出排查建议。

它还能把校园网账号密码安全地保存在 Windows 凭据管理器里。
开启开机自启动和自动登录后，程序每次开机都先在后台预检；只有确认是配置的
校园网才会显示主界面并继续认证。其他 Wi-Fi / 手机热点不会弹窗，也不会尝试认证。

主界面只保留两个 Claude：顶部品牌区的小型静态形象，以及右下角的本地帧动画。
右下角会随空闲、检测、连接、成功、等待网络切换少量像素动作；时间轴全部在
本地，不联网、不收集信息。窗口最小化或关闭时自动暂停；如果 Windows 关闭了
动画效果（或启动前设置 ECJTU_REDUCE_MOTION=1），就只显示当前状态的静态帧。

## 二、三步就能用
1. 打开程序后，会自动显示本机 IP 和默认网关（只读本机信息，不联网）。
2. 点击「检测网络」，顶部状态会实时更新；需要更多细节时展开「网络诊断」，
   可以查看每个检测项目的结果、状态和耗时。
3. 看最上面的结论：绿色=已正常联网，橙色=需要登录认证或 DNS 异常，
   红色=网络断开，灰色=无法确定。账号、自启和说明都收在右上角「设置」里。

## 三、网络诊断怎么看
本机网络接口：有没有从路由器/学校拿到一个有效的 IP 地址
默认网关：是否知道数据该发给谁（通常是路由器地址，如 192.168.1.1）
域名解析 DNS：能不能把网址（www.baidu.com）翻译成 IP 地址
外网连通性：能不能真的连上外部服务器（用 TCP 连接测试，比 ping 更可靠）
网页访问状态：会依次探测 3 个不同的连通性检测地址，再做一次 HTTPS 交叉验证。
             只要出现"被跳转""内容变成登录页""证书校验失败"，就说明被认证门户拦住了

## 四、各种结论分别是什么意思
* 绿色「网络连接正常」—— 确认已经能正常上网，放心使用。
* 橙色「已连上网络，但需要登录认证」—— 被登录页面拦住了。
  可以直接点下面的「打开认证页面」，在浏览器里登录，再回来重新检测。
* 橙色「已连上网络，疑似需要登录认证」—— 只发现了一条线索，证据还不够。
  程序不会把话说满，请点「打开认证页面」用浏览器确认一下。
* 橙色「DNS 解析异常」—— 网络是通的（能连上 IP），但域名解析不出来，
  典型表现是"能上 QQ / 微信，但网页打不开"。可以检查一下 DNS 设置。
* 红色「网络未连接」或「无法访问外网」—— 没拿到 IP，或者什么都连不上。
  先检查网线、无线连接和网络适配器是否正常。
* 灰色「无法确定网络状态」—— 证据互相矛盾，程序不硬猜。
  这时请手动用浏览器打开任意网页：弹出登录页就是要认证，能打开就是网络正常。

小知识：校园网的认证网关会"代替"目标服务器和你完成 TCP 握手，
所以"能连上"并不等于"能上网"。程序因此更看重网页的实际内容，而不是连接是否建立。

## 五、「打开认证页面」按钮
它只做一件事：用你的默认浏览器把认证页面打开，剩下的由你自己完成。
程序不会填写、也不会提交任何登录表单，更不会读取或保存账号密码。

页面地址由程序在运行时自动决定，优先使用：
（1）你自己指定的地址；（2）上次检测真实捕获到的跳转地址。
两者都没有时，就用一个通用的明文 HTTP 地址去"触发"——
认证网关会把这个请求跳转到真正的登录页面。

如果自动找到的地址不对，可以自己在项目目录下建一个 local/portal.json：
    {"portal_url": "http://你的认证页面地址/"}
这个文件不会被提交到版本库，也不需要修改任何代码。

## 六、为什么界面不会卡死
每一次网络操作都设了超时（3～4 秒），并且整轮检测都跑在后台线程里，
主界面始终保持响应，检测过程中也能随时关闭窗口。

## 七、安全与权限说明
* 不需要管理员权限，不会弹出 UAC 提权窗口。
* 不修改任何系统网络配置（不改 IP、不改 DNS、不改代理、不写注册表）。
* 不上传任何数据，也不会主动写任何文件（除非你自己创建 local/portal.json）。
* 检测过程只做四件事：读本机网卡信息、建立 TCP 连接、
  请求几个公开的连通性检测网址、做一次 HTTPS 校验。
* 「打开认证页面」只是打开浏览器，不会提交任何表单。

## 八、开机自动启动与后台模式
在「设置」里勾选「开机自动启动」后，Windows 登录时会先运行无窗口的后台预检，
不会出现 Python 控制台。确认是配置的校园网（包括已经联网的校园网）后，才显示
完整主界面：需要认证时自动提交并复查，已联网则不重复认证。

家里 Wi-Fi、手机热点或其他 Wi-Fi 不会被当作校园网，程序会安静退出；
网络暂时未就绪会在后台按退避间隔重试，达到上限后安静结束。
手动双击 run.bat 时不受预检限制，始终显示完整主界面。

## 九、如何启动
方式一：双击项目目录下的 run.bat
方式二：在项目目录打开命令行，输入：python main.py
"""


class HelpDialog(tk.Toplevel):
    """使用说明窗口。"""

    def __init__(self, master: tk.Misc):
        super().__init__(master)

        self.title("使用说明 - ECJTU Campus Network Connection")
        self.configure(bg=theme.COLORS["bg"])
        self.transient(master)          # 跟随主窗口
        self.resizable(True, True)

        self._build_widgets()
        self._insert_content()
        self._center_on_parent(master)

        # 模态：必须先关闭这个窗口，才能操作主窗口
        self.grab_set()
        self.focus_set()
        # 按 Esc 或点右上角关闭
        self.bind("<Escape>", lambda _event: self._close())
        self.protocol("WM_DELETE_WINDOW", self._close)

    # --------------------------------------------------------
    def _build_widgets(self) -> None:
        outer = tk.Frame(self, bg=theme.COLORS["bg"])
        outer.pack(fill="both", expand=True, padx=theme.sp(16), pady=theme.sp(16))

        # 白底卡片
        card = tk.Frame(outer, bg=theme.COLORS["card"],
                        highlightbackground=theme.COLORS["border"],
                        highlightcolor=theme.COLORS["border"],
                        highlightthickness=1, bd=0)
        card.pack(fill="both", expand=True)

        # Text 是"多行文本框"，这里当作"带滚动的只读文本区"来用
        self._text = tk.Text(
            card,
            # 注意：这里必须用 "char"（按字符换行）而不是 "word"（按单词换行）。
            # 原因是中文句子内部没有空格，Tk 会把"一整串中文"当成一个超长的单词，
            # 放不下时就整段挪到下一行，于是出现"1. 2. 正常，3. 单独占一行"的怪现象。
            wrap="char",
            bg=theme.COLORS["card"],
            fg=theme.COLORS["text"],
            relief="flat", bd=0, highlightthickness=0,
            font=theme.font(10),
            padx=theme.sp(16), pady=theme.sp(14),
            spacing1=theme.sp(2),              # 每段上方留白
            spacing3=theme.sp(4),              # 每段下方留白
            cursor="arrow",
        )
        scrollbar = tk.Scrollbar(card, command=self._text.yview,
                                 relief="flat", bd=0, width=theme.sp(12))
        self._text.configure(yscrollcommand=scrollbar.set)

        scrollbar.pack(side="right", fill="y")
        self._text.pack(side="left", fill="both", expand=True)

        # 配置两种标题样式：一级标题用主色，二级标题用深色加粗
        self._text.tag_configure("h1", font=theme.font(14, bold=True),
                                 foreground=theme.COLORS["primary"],
                                 spacing1=theme.sp(14), spacing3=theme.sp(6))
        self._text.tag_configure("h2", font=theme.font(11, bold=True),
                                 foreground=theme.COLORS["text"],
                                 spacing1=theme.sp(12), spacing3=theme.sp(4))

    # --------------------------------------------------------
    def _insert_content(self) -> None:
        """把说明文字按标记写进 Text 控件。"""
        self._text.configure(state="normal")
        self._text.delete("1.0", "end")

        for line in HELP_CONTENT.split("\n"):
            if line.startswith("## "):
                self._text.insert("end", line[3:] + "\n", "h2")
            elif line.startswith("# "):
                self._text.insert("end", line[2:] + "\n", "h1")
            else:
                self._text.insert("end", line + "\n")

        # 设为只读：用户不能在里面打字，但依然可以选中、复制、滚动
        self._text.configure(state="disabled")

    # --------------------------------------------------------
    def _center_on_parent(self, master: tk.Misc) -> None:
        """把窗口摆到主窗口正中间。"""
        self.update_idletasks()

        width = theme.sp(600)
        height = theme.sp(520)
        # 不要让窗口超出屏幕
        width = min(width, int(self.winfo_screenwidth() * 0.9))
        height = min(height, int(self.winfo_screenheight() * 0.85))

        try:
            parent_x = master.winfo_rootx()
            parent_y = master.winfo_rooty()
            parent_w = master.winfo_width()
            parent_h = master.winfo_height()
        except tk.TclError:
            parent_x = parent_y = 0
            parent_w = parent_h = 0

        x = parent_x + max(0, (parent_w - width) // 2)
        y = parent_y + max(0, (parent_h - height) // 2)
        x = max(0, min(x, self.winfo_screenwidth() - width))
        y = max(0, min(y, self.winfo_screenheight() - height))

        self.geometry(f"{width}x{height}+{x}+{y}")
        self.minsize(theme.sp(420), theme.sp(320))

    # --------------------------------------------------------
    def _close(self) -> None:
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()
