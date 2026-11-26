# 参赛材料风格表达端视觉核验

final result: passed

日期：2026-11-26。由当前会话执行视觉与行为检查，不属于独立Agent验收。本结果针对本轮界面规格，不作为整个PRD验收结论。

## 参照、密度与状态

| 页面 | 视觉参照 | 实际页面 |
| --- | --- | --- |
| 表达 | [参考图](docs/design/bp-aligned/references/speak.png) | [桌面截图](docs/design/bp-aligned/verification/desktop/speak.png) |
| 核对 | [参考图](docs/design/bp-aligned/references/review.png) | [桌面截图](docs/design/bp-aligned/verification/desktop/review.png) |
| 展示 | [参考图](docs/design/bp-aligned/references/show.png) | [桌面截图](docs/design/bp-aligned/verification/desktop/show.png) |

三张参照均为1487×1058像素；实际桌面截图使用1487×1058 CSS像素、`deviceScaleFactor=1`，输出相同像素尺寸，不拉伸或裁掉操作区。相应参照与实际截图在同一次看图输入中共同查看，分别比较主视觉、导航、核对框、按钮和文字层级。

首页处于未录音、未处理状态。核对页有真实上传音频和可用回放，文字手动改为“我想喝水”后截图，原始模型输出为“打开后一集”；展示页为明确确认后的同一句话，尚未点击播放。核对页的输入焦点边框是可访问性提示，提示语“确认后，由你播放”明确由用户主动发声。

补充视口为1024×900、390×844与320×740，密度均为1。移动长页截图宽390，首页高1302、音频核对页高979、展示页高928，保留真实滚动内容。移动页验证响应式行为，不冒称有单独生成的移动版参照。

## 比较结果

| 核验面 | 观察与判断 |
| --- | --- |
| 字体与层级 | 本地 Noto Sans SC 字体已加载；深蓝粗标题、大字表达、正文和辅助提示层次清楚。调整后桌面主标题约61像素，核对文字56像素，确认表达124像素；窄屏按实际宽度缩小，无标题与星星重叠 |
| 间距与布局 | 桌面保留244像素侧栏、约110像素页首、270/260/245像素主视觉和工作面板；整体阅读顺序与参考一致。平板核对区已改为单栏，手机操作纵向排列，无水平溢出 |
| 色彩与状态 | 蓝白背景、青蓝紫主按钮、深蓝文字、紫色待核对与浅青确认状态保持统一；核对提示与占位文字从过浅蓝灰改为较深的统一辅助色 |
| 图片与图标 | 原始PDF品牌标志清晰，生成星星保留透明背景，无占位图或自画SVG替代。Phosphor双层图标统一；已移除嵌套图标导致的重影。云朵延展与三维小图标细节存在下述P3差异 |
| 文案与内容 | 三页只服务表达、核对和展示。常用表达、识别结果、研究示例和手动输入按真实来源显示；本人声音、练习成绩、已连接设备等没有伪造状态 |

全视图中品牌标志、图标和输入控件已清楚可读；共同看图时也逐区域核对了这些细节，没有用缩略图作精确判断，因此未另行制作裁剪小图。字体边缘的浏览器渲染差异不作为像素完全一致的声明。

## 迭代记录

| 级别 | 初次发现与证据 | 修复及后续证据 |
| --- | --- | --- |
| P2 | [首次归一化首页](docs/design/bp-aligned/verification/initial/speak-normalized.png)标题和面板文字较参考偏小；[首次移动页](docs/design/bp-aligned/verification/initial/mobile.png)标题断行并挤向插画 | 调整字体层级和移动主视觉文字宽度；[桌面首页](docs/design/bp-aligned/verification/desktop/speak.png)、[移动首页](docs/design/bp-aligned/verification/mobile/speak.png)重新比较通过 |
| P2 | 初始录音、播音图标的父元素也产生字形，出现重影；录音状态样式与属性不一致 | 用独立图标容器并同步按下状态、处理状态及可访问名称；[最终展示页](docs/design/bp-aligned/verification/desktop/show.png)无重影，权限拒绝后状态恢复 |
| P2 | 核对提示与占位文字偏浅，提示色在浅色面板上计算对比约3.44 | 改为`#626e9d`，相同浅色面板上约4.77；[最终核对页](docs/design/bp-aligned/verification/desktop/review.png)重拍并与参照共同查看，提示可读 |
| P2 | [1024像素初次截图](docs/design/bp-aligned/verification/initial/tablet.png)重说按钮进入右侧栏；按钮右边界667.80，所属面板右边界605 | 1279像素及以下隐藏辅助提示栏，核对区单栏；[修复后截图](docs/design/bp-aligned/verification/desktop/tablet-review.png)两按钮右边界654.44与965.98，均在面板右边界991以内 |
| P2 | [带音频的早期核对页](docs/design/bp-aligned/verification/initial/review-audio-before.png)受输入框默认两行高度和操作间距影响，底部提示超出预期首屏 | 固定144像素输入框、调整局部字号和间距；[最终核对页](docs/design/bp-aligned/verification/desktop/review.png)面板实际高556，底部提示下沿1040，完整位于1058像素视口内 |

平板前后截图均来自有原录音的核对状态，最终截图中文字经过手动编辑。桌面最终核对截图已经归零滚动位置；早期工具产生的视口或滚动差异没有记作产品缺陷。

## 行为、异常与可访问性

真实权重示例、上传研究录音、手动输入、空白禁止确认、常用表达、修改后重新核对、确认展示、重新开始、帮助打开关闭与导航均实际操作通过。等待中离开及恢复检查通过；标题可获得焦点，状态变化有语义属性，图标装饰不重复朗读。

麦克风拒绝后有中文替代提示，两个录音入口均恢复可操作。当前设备本地中文音色为0，主动播放后明确提示保留文字展示；进入展示页没有自动播放。行为截图见 [帮助](docs/design/bp-aligned/verification/behavior/help.png)、[麦克风拒绝](docs/design/bp-aligned/verification/behavior/microphone-denied.png)、[音色缺失](docs/design/bp-aligned/verification/behavior/local-voice-unavailable.png)。

主要流程的`error`与`unhandledrejection`记录均为0；最终通过 browser-access 公开会话接口检查控制台错误、日志错误与运行时异常。前端类型、构建与6项测试通过，Python 43项测试及56文件静态检查通过；它们分别验证实现边界，不替代上述实际浏览器检查。

设备正向录音、本地中文实际播音与目标用户可用性研究未验证；这些限制保留在 [实现说明](docs/design/bp-aligned/implementation.md)，没有用模拟成功覆盖。

## 后续精修

仅保留P3：生成的星星云朵集中在右侧，未延展到参照横幅左侧；标准图标较参照的三维小图更简洁，部分阴影与底部波纹细节不同。不影响本轮的内容顺序、品牌识别或主要操作。

## 交付检查

- [x] 三张独立参照与实际桌面同尺寸比较。
- [x] 五类视觉核验面均检查，P2问题已修复并重新观察。
- [x] 桌面、平板与手机主要操作区域无越界。
- [x] 真实主流程、异常替代方式与设备验证限制有记录。
- [x] 本机服务保留供用户试用，不对外发布。
