---
name: scripted-game-build-release
description: 维护和使用项目配套的脚本化构建、Unity后台导出、内容热更新与发布工具，判断底座和产物复用、接续失败及核对交付。项目参数和机器工具由项目提供；不负责玩法开发、工程模板生成或未经适配的平台。
---

# 脚本化游戏构建与发布

使用本Skill携带的规则、脚本和项目绑定，不依赖其他Skill、外部流程规范或旧会话历史。用户明确限制及项目授权范围仍须遵守；安装Skill不是构建发布授权。

## 职责与入口

- 负责构建脚本维护、配置、底座/内容路线判断、后台Unity生成和导出、内容发布、失败接续、证据复核和交验。
- 在用户指定项目中读取skill-project.json中的runnerRoot、clientUrl、configUrl、environment、executionMode。不存在则识别用户指定的现有入口，缺项目/环境才询问，不以样例猜测。绑定供会话使用，runner仍读取自己的machine.json/pins.json/profile.json。
- 使用已有项目runner，保留缓存和产物；不要每轮从Skill复制或初始化工具。新设备接入或维护时才读[部署与维护](references/installation.md)。执行操作读[执行约定](references/operations.md)；只读状态用scripts/manage.py status，不触发runner或申请锁。

## 执行

现有微信/SVN/COS适配入口：

```powershell
& '<runnerRoot>\Start-UrlPipeline.cmd' -ClientUrl '<Unity工程URL>' -ConfigUrl '<原表目录URL>'
```

- executionMode=user-launch时给命令由用户启动，只读复核；agent-launch仍须该项目明确执行授权。只读请求不改文件、还原仓库、终止进程或触发构建。
- 新提交用新轮次；NewBase只表达路线意图，按该项目明确授权或已满足的条件式授权执行；Resume只接续原冻结轮次，保留来源、模式和工具锁。不能因修订号/分支名/会话改变就重建。
- 用户仅构建/禁止上传时不调用构建发布入口。当前engine无独立build-only/rollback入口，先说明限制和最小适配方案，不暗中发布、不用重建冒充回退。
- 不要求预开可视化Unity，由runner启动后台进程，不关闭用户开发中的Unity。

## 本地工程兼容入口

生成器和已有本地工程的Tools/Build-WeChatHotUpdate.ps1使用assets/Build-WeChatHotUpdate.ps1，转发scripts/project/Invoke-GameBuild.ps1。保留inspect/prepare/generate/export/content/publish、TransactionId/Owner/WhatIf语义，不把本地工程请求擅自换成双URL发布。该模式才读取[本地工程执行](references/project/微信执行流程.md)，需要部署/事务时读取该目录相应参考；不将兼容检查加入双URL路线。

### 发起与交付

本地工程按该项目明确角色/唯一执行者和环境授权执行，不自行认证角色、不由安装Skill扩大权限。事务Owner和机器锁不是会话授权。普通专项按项目已有路由交办，不全量广播；当前独立双URL工具的用户绑定优先。

可运行新包须配套同一冻结版本的资源、入口映射及实际运行核验；明确仅离线/先不发布限制仍优先，在已授权范围内连续完成，不每步骤重复索权。兼容队列需已有正确Unity进程，不能套用双URL的后台启动语义；正常超时先inspect，不关闭用户进程或自动重提。

## 携带实现与边界

assets/engine携带2.3.14代码和隔离测试（2.3.4验收基线及生成GUID保留修复），engine-manifest.json记录文件哈希。部署后无需旧工作区或game-build-release源码。项目和机器提供环境/工具/凭证，不装进Skill。

当前engine支持Windows、Unity2022.3.62f3/WebGL、微信、Luban、HybridCLR和已适配COS测试范围；runner/profile仍含Starfront测试桶与前缀，不能把任意新项目直接发布到该地址。新平台/环境必须按授权适配和隔离验证，不宣称任意Unity项目兼容。

维护时更新Skill内engine与manifest，再按项目授权同步执行目录，不静默覆盖旧工具或放宽Resume。正常使用不验证/安装整个Skill包，不新增构建步骤。项目地址、底座划分、历史验收归项目配置/交接，不写成通用常量。

## 交付

说明实际路线、原/新包路径、Base/Content、总耗时及主要阶段，区分runner远端结果、独立复核与用户真机验收。输入相同返回原目录/ZIP，不复制。技术通过不等于真机验收，收到用户回执再结清。

在授权范围修复缺陷并隔离自检，不把夹具当正式构建；不新增门禁或复杂缓存修复。根据实际开发案例迭代，未经要求不继续优化、造业务修改、创建自动任务或派发其他会话。




兼容unknown不等于不兼容或必须换base。项目用户已明确先旧base设备验证时，使用 -AllowUnprovenContent，输出pending-device-validation并保留compatible=false/unknown；不以新DLL证书全量重核为前置。项目已明确条件式授权且真人确认旧base能力不足运行失败后，可引用该已发布候选runId，以 -NewBase -UserConfirmedBaseFailure 接续新工程，不重复同方向审批；网络配置不算。没有对应项目授权不得套用，详见执行约定。
