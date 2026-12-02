# 部署与维护

Skill以链接安装到Codex扫描目录。分享整个Skill目录即可迁移能力，不带工具二进制、凭证、缓存和历史包。项目提供skill-project.json，机器/项目提供runner下machine.json/pins.json，不依赖旧项目规范或其他Skill。

## 已有项目

```text
python <Skill>/scripts/manage.py verify --runner-root <执行目录>
python <Skill>/scripts/manage.py status --runner-root <执行目录>
```

verify只读对比代码，不查工具大树，不作为每轮前置。status只读最新result的状态/阶段耗时/来源/交付，不启动进程或获取锁；result尚未生成/正在替换时报告等待，不修复。

项目绑定：

```json
{
  "skill": "scripted-game-build-release",
  "runnerRoot": "D:/BuildTools/my-project",
  "clientUrl": "https://svn.example/project/client/branches/example",
  "configUrl": "https://svn.example/project/config/branches/example",
  "environment": "project-approved-test",
  "executionMode": "user-launch"
}
```

environment标签不修改engine已有发布限制；agent-launch须项目明确授权。项目地址/凭证/角色不写死为Skill通用要求。

## 新设备执行代码

```text
python <Skill>/scripts/manage.py install --runner-root <新目录> --machine <机器配置.json> --pins <项目工具锁.json>
```

只向不存在/空目录部署包内代码及外部提供的配置，不复制源码仓库/缓存/凭证内容/历史产物，不安装工具或发布。machine含svn/unity/dotnet/git/python/coscli/cosConfig路径；pins由项目提供批准的版本/哈希、externalTrees安装路径和runtimeSources，不因文件存在自动接受新pin。改盘符需调整对应路径但保留已确认内容基线，不能拿另一版本冒充迁移。

当前engine含Starfront测试桶/前缀与Unity/微信适配，新项目/桶不能直接拿来发布，需明确环境适配和验证。项目自身程序/工具/凭证就绪属于部署条件，不是Skill携带物。

已有执行目录不自动覆盖或升级。维护时更新Skill发行源、重算manifest，经项目授权后比较并同步部署副本；保留旧检查点工具锁。正常运行不重复同步。历史绝对路径迁移本版不自动重写。

验证Skill结构、管理脚本部署/拒绝覆盖/篡改/只读状态，以及携带engine隔离测试。真实SVN测试仅临时file仓库，Unity/发布为夹具；不能冒充新设备实际构建或未覆盖平台验收。

## 本地工程兼容迁移

assets/Build-WeChatHotUpdate.ps1是框架生成器和旧工程Tools入口的统一复制源，转发本Skill的scripts/project/Invoke-GameBuild.ps1。保留原Action/TransactionId/Owner/PythonExecutable/BuildReleaseSkillPath/WhatIf；可显式ProjectPath，未指定仍取入口旁../Project。旧调用方若传BuildReleaseSkillPath，值应改为新Skill根，不能再指删除的旧目录。

该模式使用本Skill内references/project的配套规则和scripts/project的既有实现，不调用旧Skill。其资源治理机器绑定默认迁至%LOCALAPPDATA%/GameBuildTools/scripted-game-build-release/machine.json；显式GAME_BUILD_RELEASE_MACHINE_CONFIG环境变量保持兼容，配置外置，不打入Skill。双URL的machine.json/pins.json不受影响。

manage.py install只部署双URLengine；本地工程模式使用已安装Skill和生成器复制的入口，不额外部署一套runner。兼容模式原有队列/事务/资源校验不接入双URL流程。需要验证迁移时运行scripts/test_compat.py；兼容Python测试位于scripts/project，资源治理测试需B0_TEST_REFERENCE指向只读已安装工具工程，所有写入限临时夹具。
