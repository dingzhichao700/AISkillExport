# Game Framework 工具链规范

本仓库是一套可复用的 Unity Game Framework 模板与导出工具。它不包含供日常开发直接打开的工程；`Templates/GameFramework/ProjectFiles` 是复制源，复制后形成可打开的 Unity 工程。

## 每项任务的规范读取入口

开始任务先读取本文件和 [规范索引](docs/README.md)，按任务范围读取全部相关规范及引用；范围扩大时补读。涉及功能、道具、常量、GM、设置表时，读取对应表规范；项目实例还须读取专属约定。新增、移动或修订规范时同步索引和引用，并校验链接。同一规则只维护一处，不将讨论记录或项目业务数据复制为通用规则。

## 权威顺序与文档索引

优先关系、条款强度、生效与替代及“进规范”的整合修订流程，以[规范管理与冲突处理规则](docs/规范管理与冲突处理规则.md)为统一入口；替换过时正文并同步引用与版本化验收，不只追加条款。

- [`docs/目录与分包原则.md`](docs/目录与分包原则.md)：Assets、Group、图集和 UI Prefab 落位。
- [`docs/模板与导出规范.md`](docs/模板与导出规范.md)：自包含模板、导出器、验证和外部依赖边界。
- [`docs/UI功能逻辑规范.md`](docs/UI功能逻辑规范.md)：BasePanel 生命周期、监听命名和 C# 换行风格。
- [`docs/游戏业务与配置规范.md`](docs/游戏业务与配置规范.md)：业务 Model/VO、Luban 配置分层、运行时加载与新表接入。
- [`docs/场景管理规范.md`](docs/场景管理规范.md)：场景逻辑元素、Timer 驱动、视窗同步及逻辑与表现分离。
- [`docs/AIUI编辑器队列规范.md`](docs/AIUI编辑器队列规范.md)：Unity 状态识别、Play 控制、请求提交和进程边界；测试相机屏幕输出、截图恢复及结束/异常清理。
- [`docs/README.md`](docs/README.md)：专项文档索引。

- [`docs/运行时框架与加载规范.md`](docs/运行时框架与加载规范.md)：程序集边界、异步加载、Timer、帧动画及 UI 绑定。
- [`docs/微信小游戏平台规范.md`](docs/微信小游戏平台规范.md)：微信平台默认的 HybridCLR、资源加载、版本、缓存及发布协议。

专项细节只在对应文档维护，本文不复制完整路径表。

涉及框架性能、资源加载或程序集迁移时必须读取运行时专项规范；涉及微信小游戏、HybridCLR、Catalog、底座/内容版本或 CDN 发布时必须读取微信平台专项规范。微信平台采用该规范的完整默认策略；其他平台另行定义，不套用微信专属执行方式。

## 仓库定位

```text
game-framework-toolchain/
├── SKILL.md
├── AGENTS.md
├── agents/
├── docs/
├── ThirdParty/TexturePacker/{version}/{platform}/
├── Tools/
└── Templates/GameFramework/
    └── ProjectFiles/          完整但不含生成缓存的 Unity 工程源文件
        ├── Assets/
        ├── Packages/
        └── ProjectSettings/
```

普通导出禁止读取 Golden、b1 或任何外部样例工程。外部样例只能在用户明确要求“标准化回写”时作为已验收改动来源。

## 标准化回写

当用户说 **“标准化回写”** 时，将已经在样例工程中敲定并验证的可复用改动同步到本仓库：

1. Unity 源文件写入 `Templates/GameFramework/ProjectFiles`。
2. 导出流程写入 `Tools`。
3. 规范写入 `AGENTS.md` 或对应 `docs` 专项文件。
4. Addressables 或运行时资源变化时，由下一次导出现场重新构建，不维护预构建缓存。
5. 不迁入单次 Blueprint、实验 UI、美术参考图、日志、Library、Temp 或样例专属 Addressables entry。
6. 保留无关的已有修改；未经要求不提交 Git。

## 已拍板工程决策

| 项 | 决策 |
|----|------|
| Unity | `ProjectVersion.txt` 为权威版本 |
| 渲染管线 | Built-in，禁止 URP |
| 入口类 | `RookieEngine` |
| 场景 | `GameEntrance`、`UIEditor` 两个场景 |
| 后台运行 | Player Settings 默认启用 Run In Background，使桌面游戏失焦后继续运行；持久设置检查见[模板与导出规范](docs/模板与导出规范.md) |
| Input System | `activeInputHandler: 2`（Both） |
| Addressables | 按生命周期和阶段分组；旧模板五组为迁移起点，微信策略另设 configData、公共字体及程序集资源组 |
| 配置 | 模板只带通用必需配置，不迁样例业务表；微信使用 configData 独立分组并在 LoginPanel 打开时加载初始化 |

界面通过 Panel 与 Addressables 切换，不为每个界面增加 Unity Scene。

## 模板必须包含

- 完整 Luban 开发工具链：`RootFiles/文档/配置表` 中六张基础表、`ProjectFiles/ConfigResource` 和 `ProjectFiles/Tools/Luban`，详见 [配置表工具链规范](docs/配置表工具链规范.md)。导出工程的规范统一放入 `文档/规范/通用规范`，不再生成根目录 `docs`。

- 完整 `Assets`、`Packages`、`ProjectSettings`。
- 内嵌 `Packages/com.code-philosophy.luban`。
- TMP Essentials、DOTween、TexturePacker importer 和必要 Editor 工具。
- `GameEntrance`、`UIEditor`。
- Opening、Login、Option、Setting、最小 Main、GM 开发调试模块与公共 UI baseline。GM 代码属于 Main，面板及专属图集属于 default Group；详见 [GM开发调试模块规范](docs/GM开发调试模块规范.md)。
- Addressables 设置及与所选平台策略一致的组定义；平台配置及验收边界见模板与导出规范。

模板禁止包含 `Library`、`Temp`、`Logs`、`UserSettings`、`.vs`、工程文件，以及 bag、bagcartoon、baglegendary、shop、AIUI 临时生成器等实验内容。

## 导出流程

```powershell
powershell -ExecutionPolicy Bypass -File Tools/Generate-GameFrameworkProject.ps1 `
  -ProjectName GameFrameworkTest9 `
  -OutputRoot E:\UnityTemplateTest
```

流程：模板复制到系统临时 staging → 写入工程实例信息与文档 → Unity 导入编译 → 初始化并构建 Addressables → 验证 → 清理可再生 Library 缓存 → 移至最终目录。

- 默认拒绝覆盖；只有用户明确授权时使用 `-Force`。
- 导出器从仓库 `ThirdParty/TexturePacker` 部署已锁定版本到 `Project/Tools/TexturePacker/{platform}`；样例工程不得依赖个人工具目录或 Skill 仓库绝对路径。
- Addressables 不允许跳过；每次导出都从当前模板现场构建。
- Library仅清理已知可再生缓存，保留AssetDatabase索引、版本元数据与Addressables；清理后和最终交付路径均须实际重开通过，之后不再破坏已验证状态。
- Unity 未显式指定时，按模板版本在常见安装目录自动查找。
- 任何编译错误、批处理错误、缺失 marker 或无 bundle 均视为导出失败。
- 导出目标只有 `{OutputRoot}/{ProjectName}`，staging 不出现在目标目录。

## 最小验证

序列帧源动画交付遵循 [docs/序列帧动画源资源交付规范.md](docs/序列帧动画源资源交付规范.md)。模板内 `ProjectFiles/Tools/AnimationSource` 提供源资源导出及校验；源 PNG 保留完整画布，源配置与运行时图集 JSON 分开，辅助文件不进入交付根目录。

仅涉及帧动画生成与源资源导出工具时，验收限于该工具回归及源资源检查，不执行下述完整模板检查、Unity 编译或任何打包，也不将这些列为交付待办。

修改模板或导出器后运行：

```powershell
powershell -ExecutionPolicy Bypass -File Tools/Test-GameFrameworkTemplate.ps1
```

完整验收还包括：从仓库独立导出新样例、Unity 无编译错误、Addressables 构建成功、无 Missing Script/Sprite，并人工验证 `GameEntrance → Opening → Login → Option → Loading → Main`。

## 构建发布入口

构建和发布使用 `scripted-game-build-release` Skill，先阅读 [docs/构建发布规范.md](docs/构建发布规范.md)。模板生成及回写仍使用 `game-framework-toolchain`。

## 微信构建就绪基线

默认模板携带锁定的微信 SDK/HybridCLR 依赖、编译宏、程序集引用和 Login/Main 热更新配置。生成器不切换 WebGL；目标切换与本机 HybridCLR 运行时安装由 scripted-game-build-release 在实际构建阶段负责。项目 AppID/CDN 留空等待工程配置；不回写案例底座版本、DLL、AOT 或 HybridCLRData。显式 Standalone 导出仍关闭微信策略。

涉及当前帧阴影、投影锚点、镜像、离地位移或联合剔除时，读取[帧阴影组件规范](docs/帧阴影组件规范.md)。

涉及设计尺寸、全屏、safeContent、安全区或平台操作按钮避让时，读取[UI视窗与安全区适配规范](docs/UI视窗与安全区适配规范.md)。项目参数不得写入通用规则；文档与模板实现迁移分开验收。


涉及公共瞬时提示、被动UI宿主或ResourcePresentation资源策略时，读取[公共滚动提示与资源策略](docs/公共滚动提示与资源策略.md)，保留持续状态说明与需要选择的确认框。

涉及微信启动页、背景或进度条主题及其导出时，读取[微信启动页主题规范](docs/微信启动页主题规范.md)。

