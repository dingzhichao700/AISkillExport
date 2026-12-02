# 执行约定

## 来源和路线

客户端URL直接指Unity工程，配置URL直接指原表，不依赖trunk/alpha名称或相对布局。分别冻结URL、UUID、修订、内容清单；SVN全局版本增加不等于客户端改变，复用以内容和构建工具判断。

每个URL/仓库身份用脚本专用工作副本原地update，首次接管已有检出，不每轮整份复制，新URL才checkout。保留身份/目标版本/干净检查及更新后一次内容清单；意外脏改动停止，不自动revert或清未跟踪文件。不要操作用户开发副本。历史版本/输入/产物保留，Resume回到冻结修订并核对原指纹。

指定配置URL必须实际用于导表，schema/data显式映射，不能拿本地trunk替代，不回写源仓库。生成代码/资源进入本轮输出。

| 路线 | 规则 |
|---|---|
| reuse | 输入及工具相同、产物有效，返回原目录/ZIP，保留远端校验，无Unity/导出/打包 |
| content | 底座不变且实际能力满足，导表/必要热DLL编译/远端内容构建发布，不生成底座、不导出小游戏或重压原ZIP |
| base | 无有效底座、底座输入改变、确缺底层能力或明确NewBase，生成新底座/包并说明原因 |

底座范围：参与Player的AOT代码/程序集边界、运行时依赖/原生或JS插件、HybridCLR/IL2CPP及桥接裁剪、启动场景和内置资源依赖、有效平台/编译/图形/内存设置、固定启动协议/地址及影响产物的回调/模板/工具。热业务代码、配置和热程序集生成代码、远端资源通常走content；资源是否内置看真实引用。新泛型/热类型不一概换底座，真实缺已裁剪实现/桥接/原生能力才换。动态依赖仍需真实运行验证，不保证任意代码兼容。

## 缓存与完整性

沿用相同底座/工具环境Unity工程绝对路径及Library/SBP缓存，差量同步，不变C#不重写，删除同步、过期生成文件不混入。现有环境锁串行，不并行发布相同映射。工具首次/升级完整校验，普通变化按现有缓存发现，变化文件哈希，关键程序/脚本仍核pin。不手改成功回执、产物哈希或pin绕过错误，不引入复杂缓存修复。

保留小游戏/ZIP完整性。开发者工具本地默认配置只用已有精确兼容，不扩成忽略AppID/运行文件。历史路径有引用，不擅删/搬；跨设备历史产物迁移另核绝对路径，不保证换盘后直接Resume。


2.3.8在原兼容性步骤消费绑定底座/WASM/符号与完整注册锚点的M2N和旧值类型映射；枚举/this按运行时ABI归一，泛型方法与未知布局不凭桥接表新增证明。项目的已核整表证据置于runner的v2/cache/bridge-evidence，属于底座证据，不随Skill携带项目缓存。无可信锚点仍保守，不按接口名白名单放行；配置/无改动轮次不新增此项读取。检查器修复不自动回退、重建或发布旧底座。

## 发布与权限

只操作项目明确授权的环境/桶/前缀，不改公共/生产/其他底座映射。不可变对象本轮按地址和预期SHA核验一次，deploy/activate/verify共用；写入/预期改变则失效。缺失补传再验，内容冲突停止，不覆盖历史对象。

已有防覆盖实验上传前一次，绑定工具/凭证配置/前缀；激活前绑定变化停止。切换前读current对比基线，全部对象有效再激活，切后重读current/bootstrap。本机锁不是跨机原子CAS。失败不自动覆盖他人发布，不冒称成功。

凭证在机器外置文件，不入Skill/版本库/日志/分享包。不提交用户源码、不改桶权限、不删历史、不新建自动任务。维护、自检、只读状态不等于发布请求。执行拒绝如实保存脱敏原因，不换壳绕过。

## 接续及验收

Resume只用于原冻结输入/模式/工具，新提交或普通升级开新轮次；不取消真实差异和资源治理错误。用户禁止上传优先；无支持入口时先说明，不把构建发布命令当仅构建。

从result起止统计耗时，区分启动工具/源码/选择/Unity/远端。整个Unity阶段不等于资源构建时间；无改动复用和内容更新分开比较，不把预计优化当实测。

分别登记脚本成功、runner报告远端verified、专项独立核验和用户原包真机通过。交付Base/Content和minigame/ZIP路径，GM实际加载值才是设备版本。匹配底座原包完全退出再进，不用换包/清缓存冒充同底座热更新。真机回执写项目交接，不改已哈希delivery。未覆盖类型随实际开发补测，不转成每轮前置清单。

精确双修订：在双URL命令追加 `-ClientRevision <客户端数字r> -ConfigRevision <配置数字r>`（Python入口为 `--client-revision` / `--config-revision`）。必须成对提供非负数字；不传保持原HEAD冻结行为。精确模式的svn info同时使用 `-r N` 和 `URL@N`，返回目录修订须等于N；不存在/不匹配即失败，不回退HEAD。input.json中sources记录实际两数字r。Resume不重新查询HEAD，省略修订沿原冻结，提供时必须两者都与原冻结相同；工具升级锁保持，不允许用2.3.9接续旧工具轮次。单独冻结参数不是执行授权；user-launch与唯一发布负责人不变。

## 兼容分流与项目授权（2.3.12）

兼容检查区分compatible、incompatible、unknown。真实missing/missing-assembly及已证明缺失的ABI不因候选政策放行；编译、资源治理、导出及发布一致性检查保持。unknown不伪写compatible=true，也不自动转新底座。

项目用户明确授权先旧底座设备验证时，新轮次原命令加 `-AllowUnprovenContent`（Python `--allow-unproven-content`）。仅unknown继续选定旧base的content路线，原目录/ZIP保持，compatibility.json仍compatible=false并列出unknown；result/delivery记录compatibilityStatus与deviceStatus为pending-device-validation、unknownRequirements和selectedBase，远端verified只表示发布校验，不表示设备通过。无该项目授权不得使用该参数；其他项目不因本项目约定自动授权。未带政策参数的unknown仅exit13停止，不自动Generate/Export，不要求新底座批准。

政策值随新input冻结，Resume不得改变；新源/工具升级用新run。候选复用仍保留pending及unknown，不能因相同代码/产物存在就升级为兼容。已有有限静态证据可以消费；证书失配只保留unknown，**不要求继续全量证书重核、逐方法/WASM研究作为发布前置**。

新底座仍按该项目实际用户授权范围执行。若用户已经明确条件式授权“先旧base真机测，确认因base能力运行不通后导出新工程”，唯一发布负责人只在收到该真人确认后，用相同冻结来源/工具的新run命令加 `-AllowUnprovenContent -NewBase -UserConfirmedBaseFailure <该已发布候选runId>`；Python为 `--allow-unproven-content --new-base --user-confirmed-base-failure <runId>`。引用轮须succeeded且delivery为pending-device-validation，双源和工具须匹配。此参数是执行者对真实用户确认的明确声明，不是工具自行诊断；网络/配置/业务错误、未测试、只见unknown均不能使用。不重复同方向审批，不再要求另一份ApproveBase。没有上述项目条件式授权或条件未满足时，不能借此生成；一般新base仍先必要性报告/既有显式批准入口。旧NewBase本身不是用户授权，真实缺能力如实交代，不自动换base。

当前空ThemeAssets目录meta的精确语义修复保留；其他资产、引用和真实底座变化不泛忽略。托管委托方向修复及已有闭合证据保留，但不把所有generic名字当支持。不改历史failed/false回执、成功记录、固定输入或发布映射来通关。user-launch及唯一执行者保持。

## 成功记录选择与远端基线（2.3.13）

同一base只考虑最新已知成功record；历史输入精确命中但该base已有后续合法发布时，走最新同base记录的content，不复用过期pointer或默默回滚。候选记录仍核原完整性，跨base不借指针；snapshot及activate前fresh读取保留，None/未知远端修改/真正并发仍拒绝，不用远端当前值直接刷新历史record。

空ThemeAssets目录meta语义迁移使用原冻结SHA绑定的77字节项目归档 v2/cache/source-proofs/<sha256>.meta，不依赖后续可变Unity工作目录。归档必须匹配原成功result的冻结源条目及record预期大小/SHA，并核当前目录为空和GUID无引用；缺失/损坏阻断并说明证据缺失，不能因此猜新base。该项目证据随历史项目缓存携带，不装进通用Skill。不改旧runs/record/产物，只在内存归一选择。工具升级后新标准轮次，不能Resume旧冻结工具或手改其plan。2.3.12已授权纯unknown旧base待真机候选规则保持。

## 连续内容更新的原底座元数据（2.3.14）

seed_content按完整目标manifest.aot（既有条目与本轮generic-owner并集）准备，不只拷贝本轮新增owner。每项优先原base metadata/assets，原assets从未含该项时从同base已登记compiler DLL补齐；当前manifest与原base cache-record的baseVersion、metadata路径及完整预期清单须一致，源/目标SHA须匹配原记录。真缺源、来源hash错或跨base不能借文件。引用列表按完整manifest同步，普通无需补充时保持原字节/时间戳。只写本轮工作工程及本轮content-base-manifest，不改原manifest/metadata/record，不据此换base；工具升级新标准轮次，不盲Resume旧冻结工具。
