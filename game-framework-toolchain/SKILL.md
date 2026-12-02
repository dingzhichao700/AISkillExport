---
name: game-framework-toolchain
description: Generate, validate, maintain, and standardize the self-contained Game Framework Unity template toolchain. Use when creating a sample Unity project, inspecting or repairing Templates/Tools/docs, validating Addressables or generated project structure, or syncing approved sample-project changes back into the reusable template.
---

# Game Framework Toolchain

Treat the directory containing this file as the repository root. Resolve every bundled path relative to it.

## Start every task

1. Read `AGENTS.md` completely.
2. Read `docs/目录与分包原则.md` for Assets paths, groups, atlases, Prefabs, UI exports, or Addressables placement.
3. Read `docs/模板与导出规范.md` for template, generator, or validation work.
4. Inspect `git status --short`; preserve unrelated and pre-existing changes.
5. Classify the request as inspection, generation, repair, or standardization. Do not broaden its scope.
6. For AIUI preview queues, Unity editor lifecycle control, test cameras, offscreen captures, or test teardown, read `docs/AIUI编辑器队列规范.md` (screen output, capture restoration, and owned-resource cleanup).

## Generate a sample project

1. Require the user to provide the sample project's export root directory as an explicit plaintext path at least once in the current conversation. After it has been provided, reuse the most recently provided export root for later generation requests in the same conversation unless the user supplies a different path. Ask for the path only when the current conversation has no previously provided export root. Do not infer it from examples, environment variables, defaults, nearby directories, or another conversation.
2. Run `Tools/Test-GameFrameworkTemplate.ps1` before generation.
3. Inspect `Tools/Generate-GameFrameworkProject.ps1` parameters and resolve the exact output root, project name, and matching Unity editor.
4. Use only `Templates/GameFramework/ProjectFiles` as the Unity project source. Never read or clone another Unity project.
5. Never overwrite an existing target unless the user explicitly authorizes replacement and `-Force` is supplied.
6. Run the generator with the user-provided path passed explicitly to `-OutputRoot`; pass `-UnityEditor` only when auto-detection cannot find the template version.
7. Treat generation as incomplete until Unity compilation, Addressables output, final structural validation, safe Library pruning, actual reopening after pruning and at the final delivery path, pinned HybridCLR dependency integrity, and a fresh non-batch startup-flow run at the final delivery path pass.

## Standardize approved changes

When the user says **标准化回写**:

1. Use only changes already accepted in a sample project or explicitly approved by the user.
2. Diff the verified sample against `Templates/GameFramework/ProjectFiles` and identify the reusable source of each change.
3. Sync reusable Unity files into `ProjectFiles`, workflow changes into `Tools`, and rules into `AGENTS.md` or `docs`.
4. Do not copy run-specific Blueprints, generated UI art, Prefabs, logs, file IDs, sample-only Addressables entries, or generated Unity directories unless explicitly promoted into the baseline.
5. Always rebuild Addressables during generation; do not add or copy a prebuilt Addressables cache.
6. Run template validation after the writeback. Do not commit Git unless explicitly requested.

## Validate outputs

For configuration tooling and export layout, read `docs/配置表工具链规范.md`.
Export `RootFiles` beside `Project`, map repository docs to `文档/规范/通用规范`,
and include the six baseline workbooks, ConfigResource scripts/configuration,
and the complete locked Luban generator. Run the JSON/bin generation check;
the embedded Unity package alone is not a complete Luban development toolchain.

The baseline includes the Main-owned GM development module, its default-group panel/atlas, and generic GMResource commands. Follow `docs/GM开发调试模块规范.md` when migrating or extending it.

Check proportionally to the change:

- the template contains `Assets`, `Packages`, `ProjectSettings`, embedded dependencies, and no external-project reference;
- no duplicated `docs/docs` or Unity-generated directories exist in the template;
- Unity logs contain no compiler or batch execution errors;
- Prefab Sprite GUIDs resolve and no Missing references remain;
- Addressables entries use canonical paths without sample-only content or duplicates;
- Player Content produces its success marker, catalog, settings, and bundles;
- Library pruning preserves `com.unity.addressables`, AssetDatabase indexes and version metadata; actual reopening passes after pruning and at the final path, with no further invalidating cleanup after that check;
- owned temporary staging directories are cleaned after completion.

## Animation source delivery

This workflow ends at frame-animation generation, source PNG/config export and
source-delivery validation. Do not run Unity compilation, Addressables builds,
atlas packing, player builds or full-project validation for this workflow.
These are not pending checks or prerequisites for animation delivery. For changes
limited to this tool, run `Tools/Tests/test_animation_source.py` and inspect the
source output; the sample-project generation requirements above do not apply.

For character actions, effects, or other frame-sequence source delivery, read
[docs/序列帧动画源资源交付规范.md](docs/序列帧动画源资源交付规范.md).
Use the template's `Tools/AnimationSource/animation_source.py export` and `validate`
commands after the producing skill has approved PNGs. Require confirmed duration
and original-canvas pivot; never infer them from frame count or example values.
Each animation contains only `animation.json` and consecutive `001.png` etc. in
one directory. Keep full aligned canvases and Alpha; do not apply scale to PNGs.
Keep previews and reports outside the delivery root. Validate structure and pixels,
then visually review alignment, background contamination and clipping. This step
does not pack atlases or implement runtime behavior. Check the selected packer's
pivot convention before integration; the documented downstream contract is a target.

## Delivery report

Report changed source files, output path, relevant validation and uncommitted state.
Report pending Unity-only checks only for Unity project work, never for the
standalone frame-animation generation/export workflow.

## Build and release existing projects

Use the sibling `scripted-game-build-release` Skill for platform builds, content updates and deployment. Read `docs/构建发布规范.md`. This skill still owns template generation and its required Addressables validation. The generator copies the compatibility entry from `../scripted-game-build-release/assets`; install both skills from this repository.

Default generation is WeChat-ready (pinned package dependencies, assembly references, symbol and hot-update assembly settings). Do not switch Unity to WebGL during generation. scripted-game-build-release owns target selection and machine-specific HybridCLR preparation; project AppID/CDN are supplied before release. Explicit Standalone remains supported.

