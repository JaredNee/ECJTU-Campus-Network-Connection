# Claude 像素形象素材

这些透明 PNG 来自用户提供的 Claude 像素风参考图。静态图的处理只做了两件事：

1. 裁掉四周的白色留白；
2. 把白色 / 近白色背景和底部浅灰地面线变透明，保留橙色身体、深色眼睛、
   灰色尾巴和原图的抗锯齿 / 压缩像素。

没有重绘、重新配色、平滑或添加阴影。透明通道是硬边（非 0 即 255）。
图片全部随项目离线分发，运行时不会访问网络。

| 文件 | 裁切后尺寸 | 来源附件 | 当前用途 |
|---|---:|---|---|
| `claude-front.png` | 74×49 | 117×76 正面参考图（JPEG） | 顶部品牌、窗口图标、动画源图 |
| `claude-side-left.png` | 84×42 | 121×63 侧身参考图（PNG） | 保留的备选静帧，当前不放入主界面 |
| `claude-side-right.png` | 71×48 | 84×61 侧身参考图（PNG） | 保留的备选静帧，当前不放入主界面 |
| `claude-side-left-alt.png` | 82×47 | 117×66 侧身参考图（JPEG） | 保留的备选静帧，当前不放入主界面 |

## 右下角本地帧动画

整个主界面现在只显示两个 Claude：顶部品牌区的静态 `claude-front.png`，
以及主内容右下角由 `AnimatedMascot` 播放的一个动态 Claude。

动态帧在 `motion/`，时间是 `motion.json`。它们只基于上面用户提供的
`claude-front.png` 做少量原创像素编辑：修改眼睛姿态、整体上下位移 1–4 像素、
添加原创的小笔记本电脑和像素星光。没有使用参考插件的任何 Clawd 帧图。

状态、时长和循环方式：

| 状态 | 帧数与节奏 | 循环 | 静态降级 |
|---|---|---|---|
| `idle` 空闲 | 5 帧；约 2.5 秒静立后眨眼，再静立约 2.6 秒 | 循环 | 睁眼静立帧 |
| `detecting` 正在检测 | 4 帧；小幅上下跳动，约 0.84 秒一轮 | 循环 | 起始帧 |
| `connecting` 正在连接 | 4 帧；专注看原创笔记本，屏幕光标与代码条闪烁，约 1.5 秒一轮 | 循环 | 专注起始帧 |
| `success` 连接成功 | 5 帧；开心弯眼、跳起、两颗像素星光，约 1.04 秒 | 一次性，播完回 `idle` | 第 0 帧 |
| `waiting` 等待网络 | 2 帧；半垂眼，每 1.3 秒缓慢下沉 1 像素再回来 | 循环 | 半垂眼帧 |

`tools/generate_mascot_motion.py` 是可复现的离线生成脚本（仅开发时需要
Pillow；运行程序不需要）。清单里的单帧时长、`loop`、`still` 与总帧几何
都可由测试检查。运行时的最近邻缩放与 DPI 档位在 `ui/mascot.py`：
100% 为 0.75x，150% 用原始 88×60 像素，200% 为 1.5x。

可直接查看 `docs/animation-preview.gif`（按真实帧时长播放）与
`docs/animation-storyboard.png`（逐帧序号 / 毫秒 / 循环与 still）。

播放器只有一个 Tk `after` 定时器；窗口最小化 / 不可见 / 关闭时暂停并取消它。
减少动态效果时停在当前状态的 `still` 静态帧，不会启动定时器。默认遵循
Windows 的“显示动画”系统设置；也可在启动前设置 `ECJTU_REDUCE_MOTION=1`
（或 `0` 取消覆盖）。

## 许可与参考边界

* 上述静态图是用户在本任务中提供的素材；动态帧只从用户的
  `claude-front.png` 派生，属于本项目对用户素材的简化改编。
* 设计调研参考了 `Nwflower/dsh-claude-style`（master tree
  `7100ccef27e11fdb116bd553eb97ff2daa5d6e78`）的 README、STYLE、
  MASCOT-PACKS、mascot-player、pack-motion 与 crab 元数据。
* 该参考项目的**代码**是 MIT；但其 **Clawd / pixel crab 帧图不在 MIT 范围内**，
  原仓库 LICENSE 明确说明 Clawd 属于 Anthropic 且相关帧保留其权利。因此本项目
  **没有复制或打包任何来自该仓库的动画图片、字体或代码**，只借鉴了
  “有限状态、帧时长、循环 / 一次性、减少动态效果、隐藏时暂停”等设计思路。
* 右下角帧图中的笔记本、星光与眼睛编辑是本次原创的简化像素绘制。
* 根 [LICENSE](../../LICENSE) 的 MIT 只覆盖原创代码与原创文档；本目录图像及其截图 /
  动画预览不纳入 MIT，完整说明见 [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md)。

打包时请把整个 `assets/` 目录作为只读数据一起打进程序（详见
`docs/PACKAGING.md`）；用户配置仍只从 `config.base_dir()` 读取。
