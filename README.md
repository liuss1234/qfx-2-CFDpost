# QFlux → CFD-Post 转换小程序

![界面预览](app_preview.png)

## 源码运行

运行环境为 Windows、Python 3.11 和 Tkinter，不依赖第三方 Python 运行库。
首次运行前复制本机配置：

```powershell
Copy-Item config.example.json config.json
python app.py
```

也可以双击 `run_app.bat`；若窗口没有出现，使用 `run_app_debug.bat`
查看错误。`config.json` 保存本机安装目录，不提交到 Git。

## 构建 Windows 分发包

```powershell
python -m pip install -r requirements-build.txt
pyinstaller --clean --noconfirm QFlux_CFDPost_Converter.spec
```

构建结果位于 `dist/QFlux_CFDPost_Converter/`。EXE、ZIP 和构建缓存均不提交，
需要通过 GitHub Release 分发。

## 启动

双击：

```text
run_app.bat
```

若界面没有出现，运行 `run_app_debug.bat` 查看 Python 错误。

## 界面结构

程序按从左到右四段显示：

1. QFlux 输入：选择 `.qfx` 和 `.dat`；
2. 中间交换：复用全局 `*.named.msh` 缓存并生成 `*.results.cgns`；
3. Fluent 桥接：生成同名的 `*.named.cas.h5` 和 `*.named.dat.h5`；
4. CFD-Post：本机加载并检查域、变量和边界。

所有文件默认继承 DAT 主文件名。例如：

```text
project-00018.dat
  → 全局缓存 project.named.msh（同一 QFX 只生成一次）
  → project-00018.results.cgns
  → project-00018.named.cas.h5
  → project-00018.named.dat.h5
```

## 操作

1. 选择 QFlux `.qfx`；
2. 选择对应结果 `.dat`；
3. 选择输出目录；
4. 选择字段策略：
   - 推荐字段：压力、温度、三向速度、k；
   - 全部字段：QFlux API 的全部 ScalarID；
   - 自定义字段：按 QFlux fieldName 或显示名称填写；
5. 点击“一键转换并打开 CFD-Post”。

## 多工况

点击右上角“多工况”，支持两种模式：

1. **同一工程多结果**：选择一个 QFX，再添加多个 DAT；命名网格只导出一次。
2. **多工程多结果**：逐次点击“添加工程 + 结果”，为不同 QFX/DAT 组合建立工况。

每个 DAT 保持独立结果 CGNS 和 Fluent CAS/DATA。若不同工程存在相同 DAT
文件名，自动增加 QFX 前缀避免覆盖。

批量任务启用了以下性能策略：

- 同一 QFX 的命名网格放入全局缓存，后续 DAT 直接复用；
- 已完成且输入文件、字段策略、软件目录未变化的工况直接跳过；
- 同一 QFX 的多个 DAT 合并到一次 QFlux 会话中导出结果场；
- Fluent 单实例核数可在“程序目录”中设置，范围为 1–4；
- 待转换工况最多使用两个 Fluent 实例重叠执行，其余工况排队。

缓存位于：

```text
%LOCALAPPDATA%\QFlux_CFDPost_Converter\cache
```

如需释放磁盘空间，可在程序关闭后删除该目录；下一次任务会自动重建。

全部转换完成后，程序会在一个 CFD-Post 进程中依次加载所有结果 DATA。

也可以分阶段执行：

- 仅生成中间文件；
- Fluent 转换；
- CFD-Post 验收。

主按钮“一键转换并打开 CFD-Post”会在完成 Fluent case/data 后直接启动
CFD-Post 并加载结果 DATA。

## 程序目录设置

点击窗口右上角“程序目录”，填写：

- QFlux 安装目录；
- Fluent 安装目录；
- CFD-Post 安装目录；
- Fluent 批处理核数（1–4）。

填写安装目录即可，程序会自动寻找：

```text
qfx2msh.exe
pyQFlux.exe
ntbin\win64\fluent.exe
bin\cfdpost.exe
```

工具只在本机运行，建议填写：

```text
Fluent 目录      D:\Program Files\ANSYS Inc\v252\fluent
CFD-Post 目录    D:\Program Files\ANSYS Inc\v252\CFD-Post
```

不再使用 SSH、SCP 或远程 RDP 启动。

## 环境配置

`config.json` 保存：

- QFlux 安装目录；
- Fluent 安装目录；
- CFD-Post 安装目录；
- `fluent_cores`，默认 `4`。

QFlux 场导出脚本和 CFD-Post 探针已包含在发布包中。

修改机器或 ANSYS 版本时，只需要更新该文件。

## 输出

每次任务在输出目录生成：

- 结果场 CGNS；
- Fluent case/data；
- Fluent 日志；
- CFD-Post 日志；
- CFD-Post 验收 JSON；
- 流水线清单 `*.manifest.json`。

命名 MSH 不再复制到每个结果目录，而是保存到上述全局缓存。

## 自检

```powershell
python pipeline.py
python app.py --self-test
```

`pipeline.py` 自检命名继承规则，`app.py --self-test` 自检界面能否成功构建四个阶段卡片。
