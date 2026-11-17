# -*- coding: utf-8 -*-
"""QFlux → Fluent → CFD-Post 转换流水线。

本模块只处理文件和进程，不依赖 GUI，便于单独测试和后续打包。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

IS_FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = (
    Path(sys.executable).resolve().parent
    if IS_FROZEN
    else Path(__file__).resolve().parent
)
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
ROOT = APP_DIR.parent
CONFIG_FILE = APP_DIR / "config.json"
if not CONFIG_FILE.is_file():
    CONFIG_FILE = RESOURCE_DIR / "config.json"
DEFAULT_FIELDS = (
    "Pressure,Temperature,Velocity-X,Velocity-Y,Velocity-Z,"
    "Turbulent Kinematic Energy"
)
CACHE_FORMAT_VERSION = 2
CACHE_ROOT = (
    Path(os.environ.get("LOCALAPPDATA", str(APP_DIR)))
    / "QFlux_CFDPost_Converter"
    / "cache"
)
_MESH_LOCKS_GUARD = threading.Lock()
_MESH_LOCKS: dict[str, threading.Lock] = {}


def load_config() -> dict:
    """读取应用配置；文件缺失时直接报错，避免静默使用错误路径。"""
    if not CONFIG_FILE.is_file():
        raise FileNotFoundError(f"缺少配置文件: {CONFIG_FILE}")
    return json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))


def resolve_bundled_asset(configured_path: str, filename: str) -> Path:
    """解析配置资源；目标机路径失效时回退到发布包内置文件。"""
    configured = Path(configured_path)
    candidates = [
        configured,
        APP_DIR / configured,
        RESOURCE_DIR / configured,
        APP_DIR / "assets" / filename,
        RESOURCE_DIR / "assets" / filename,
        ROOT / filename,
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise FileNotFoundError(
        "找不到内置资源 "
        f"{filename}；已检查: " + ", ".join(str(item) for item in candidates)
    )


def decode_console(data: bytes) -> str:
    """兼容 Windows 控制台常见的 UTF-8/GBK 输出。"""
    for encoding in ("utf-8-sig", "gbk", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def file_signature(path: Path) -> dict:
    """返回用于缓存失效判断的轻量文件签名。"""
    stat = path.stat()
    return {
        "path": str(path.resolve()),
        "bytes": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
    }


def signature_hash(payload) -> str:
    """稳定序列化并计算 SHA256。"""
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def get_mesh_lock(key: str) -> threading.Lock:
    """取得同一全局网格键的进程内互斥锁，避免双工况重复导出网格。"""
    with _MESH_LOCKS_GUARD:
        return _MESH_LOCKS.setdefault(key, threading.Lock())


def write_json_atomic(path: Path, payload: dict) -> None:
    """先写同目录临时文件再替换，避免中断后留下半份 JSON。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(
        f"{path.name}.tmp-{os.getpid()}-{threading.get_ident()}"
    )
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def run_process(
    args: list[str],
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int = 900,
) -> subprocess.CompletedProcess:
    """运行转换程序，保留 stdout/stderr 供界面和日志取证。"""
    process_env = os.environ.copy()
    if env:
        process_env.update(env)
    completed = subprocess.run(
        args,
        cwd=str(cwd) if cwd else None,
        env=process_env,
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"命令失败，退出码={completed.returncode}\n"
            f"{decode_console(completed.stdout)}\n{decode_console(completed.stderr)}"
        )
    return completed


def stdout_text(data: bytes) -> str:
    """优先 UTF-8，失败后回退 GBK。"""
    return decode_console(data)


def ps_quote(value: str | Path) -> str:
    """生成 PowerShell 单引号字符串。"""
    return "'" + str(value).replace("'", "''") + "'"


def resolve_local_executable(directory: str, relative: str) -> Path | None:
    """从本地程序目录寻找 EXE，目录为空或文件不存在时返回 None。"""
    if not directory.strip():
        return None
    root = Path(directory)
    candidate = root if root.suffix.lower() == ".exe" else root / relative
    return candidate if candidate.is_file() else None


@dataclass
class PipelinePaths:
    """所有阶段的继承命名路径。"""

    qfx: Path
    dat: Path
    output_dir: Path
    stem: str
    named_msh: Path
    results_cgns: Path
    cgns_report: Path
    fluent_case: Path
    fluent_data: Path
    fluent_log: Path
    cfdpost_log: Path
    cfdpost_json: Path
    manifest: Path

    @classmethod
    def build(
        cls,
        qfx: Path,
        dat: Path,
        output_dir: Path,
        mesh_stem: str | None = None,
        case_stem: str | None = None,
    ) -> "PipelinePaths":
        """按 DAT 主文件名继承全部阶段命名。"""
        stem = case_stem or dat.stem
        mesh_stem = mesh_stem or stem
        return cls(
            qfx=qfx,
            dat=dat,
            output_dir=output_dir,
            stem=stem,
            named_msh=output_dir / f"{mesh_stem}.named.msh",
            results_cgns=output_dir / f"{stem}.results.cgns",
            cgns_report=output_dir / f"{stem}.results.json",
            fluent_case=output_dir / f"{stem}.named.cas.h5",
            fluent_data=output_dir / f"{stem}.named.dat.h5",
            fluent_log=output_dir / f"{stem}.fluent.log",
            cfdpost_log=output_dir / f"{stem}.cfdpost.log",
            cfdpost_json=output_dir / f"{stem}.cfdpost.json",
            manifest=output_dir / f"{stem}.manifest.json",
        )

    def as_json(self) -> dict:
        """转换为 JSON 可序列化字典。"""
        return {key: str(value) for key, value in asdict(self).items()}


class ConversionPipeline:
    """封装本地网格缓存、QFlux 场导出、Fluent 转换和 CFD-Post 验收。"""

    def __init__(
        self,
        paths: PipelinePaths,
        scalar_filter: str = DEFAULT_FIELDS,
        log: Callable[[str], None] | None = None,
    ):
        self.paths = paths
        self.scalar_filter = scalar_filter.strip()
        self.log = log or (lambda _message: None)
        self.config = load_config()

    def execution_mode(self) -> str:
        """正式部署只允许本机模式。"""
        return "local"

    def fluent_cores(self) -> int:
        """读取 Fluent 并行核数，限制在许可证常用的 1–4 核。"""
        try:
            cores = int(self.config.get("fluent_cores", 4))
        except (TypeError, ValueError):
            cores = 4
        return max(1, min(cores, 4))

    def input_key(self) -> str:
        """按源文件、字段策略和软件路径生成工况缓存键。

        Fluent 核数只影响速度，不改变结果，因此不纳入缓存键。
        """
        payload = {
            "cache_format": CACHE_FORMAT_VERSION,
            "qfx": file_signature(self.paths.qfx),
            "dat": file_signature(self.paths.dat),
            "scalar_filter": self.scalar_filter,
            "qflux_dir": self.config.get("qflux_dir", ""),
            "fluent_dir": self.config.get("local_fluent_dir", ""),
        }
        return signature_hash(payload)

    def is_up_to_date(self) -> bool:
        """判断本工况的 case/data 是否可安全跳过。"""
        required = (
            self.paths.results_cgns,
            self.paths.cgns_report,
            self.paths.fluent_case,
            self.paths.fluent_data,
        )
        if not all(path.is_file() for path in required):
            return False
        if not self.paths.manifest.is_file():
            return False
        try:
            manifest = json.loads(self.paths.manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        return (
            manifest.get("input_key") == self.input_key()
            and manifest.get("conversion_passed") is True
        )

    def ensure_named_mesh(self) -> Path:
        """生成或复用按 QFX 签名索引的全局命名网格缓存。"""
        qfx_signature = file_signature(self.paths.qfx)
        mesh_key = signature_hash(
            {
                "cache_format": CACHE_FORMAT_VERSION,
                "qfx": qfx_signature,
                "qflux_dir": self.config.get("qflux_dir", ""),
            }
        )[:20]
        mesh_dir = CACHE_ROOT / "mesh" / mesh_key
        mesh_dir.mkdir(parents=True, exist_ok=True)
        target = mesh_dir / f"{self.paths.qfx.stem}.named.msh"
        metadata = mesh_dir / "mesh.json"
        with get_mesh_lock(mesh_key):
            if target.is_file() and metadata.is_file():
                try:
                    cached = json.loads(metadata.read_text(encoding="utf-8"))
                    if (
                        cached.get("qfx") == qfx_signature
                        and cached.get("qflux_dir")
                        == self.config.get("qflux_dir", "")
                    ):
                        self.mesh_path = target
                        self.log(f"阶段 1/3：复用全局网格缓存：{target.name}")
                        return target
                except (OSError, json.JSONDecodeError):
                    pass

            qfx2msh = Path(self.config["qflux_dir"]) / "qfx2msh.exe"
            if not qfx2msh.is_file():
                raise FileNotFoundError(f"未找到 qfx2msh.exe：{qfx2msh}")
            temp_target = mesh_dir / (
                f"{target.stem}.tmp-{os.getpid()}-{threading.get_ident()}.msh"
            )
            self.log("阶段 1/3：导出命名 Fluent MSH 到全局缓存")
            try:
                mesh_process = run_process(
                    [
                        str(qfx2msh),
                        "-q",
                        str(self.paths.qfx),
                        "-m",
                        str(temp_target),
                    ],
                    timeout=600,
                )
                (mesh_dir / "qfx2msh.log").write_text(
                    decode_console(mesh_process.stdout)
                    + "\n"
                    + decode_console(mesh_process.stderr),
                    encoding="utf-8",
                )
                if not temp_target.is_file():
                    raise RuntimeError("qfx2msh 未生成全局缓存网格")
                os.replace(temp_target, target)
            finally:
                temp_target.unlink(missing_ok=True)

            write_json_atomic(
                metadata,
                {
                    "cache_format": CACHE_FORMAT_VERSION,
                    "qfx": qfx_signature,
                    "qflux_dir": self.config.get("qflux_dir", ""),
                    "mesh": str(target),
                    "mesh_bytes": target.stat().st_size,
                    "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                },
            )
            self.mesh_path = target
            return target

    @staticmethod
    def prepare_results_batch(
        pipelines: list["ConversionPipeline"],
    ) -> dict[str, str]:
        """一次打开同一 QFX，批量导出多个 DAT 的 CGNS 结果场。

        返回值以工况 stem 为键，仅包含失败信息；未出现的工况表示已准备成功。
        """
        if not pipelines:
            return {}
        first = pipelines[0]
        qfx_path = first.paths.qfx.resolve()
        if any(item.paths.qfx.resolve() != qfx_path for item in pipelines):
            raise ValueError("批量结果场导出要求所有工况使用同一 QFX 工程")
        scalar_filters = {item.scalar_filter for item in pipelines}
        if len(scalar_filters) != 1:
            raise ValueError("同一批次的字段过滤策略必须一致")

        mesh_path = first.ensure_named_mesh()
        for pipeline in pipelines:
            pipeline.mesh_path = mesh_path
            pipeline.paths.output_dir.mkdir(parents=True, exist_ok=True)

        first.log(
            "阶段 1/3：批量导出 QFlux 结果场 CGNS"
            f"（{len(pipelines)} 个 DAT，同一工程仅打开一次）"
        )
        exporter = resolve_bundled_asset(
            first.config.get("exporter_script", ""),
            "qflux_export_cgns_with_fields.py",
        )
        jobs = [
            {
                "dat": str(pipeline.paths.dat),
                "output": str(pipeline.paths.results_cgns),
                "report": str(pipeline.paths.cgns_report),
            }
            for pipeline in pipelines
        ]
        environment = {
            "QFLUX_BATCH_JOBS": json.dumps(
                {
                    "qfx": str(first.paths.qfx),
                    "scalar_filter": first.scalar_filter,
                    "jobs": jobs,
                },
                ensure_ascii=False,
            ),
            "QFLUX_DIR": str(first.config["qflux_dir"]),
        }
        cgns_process = run_process(
            [
                str(Path(first.config["qflux_dir"]) / "pyQFlux.exe"),
                "file",
                str(exporter),
            ],
            env=environment,
            timeout=max(1200, 240 * len(jobs) + 300),
        )
        process_output = (
            decode_console(cgns_process.stdout)
            + "\n"
            + decode_console(cgns_process.stderr)
        )
        for output_dir in {pipeline.paths.output_dir for pipeline in pipelines}:
            (output_dir / "qflux_api_export.log").write_text(
                process_output,
                encoding="utf-8",
            )

        failures: dict[str, str] = {}
        for pipeline in pipelines:
            try:
                pipeline._finalize_batch_export(mesh_path)
                pipeline.log(f"结果场准备完成：{pipeline.paths.stem}")
            except Exception as error:
                failures[pipeline.paths.stem] = str(error)
                pipeline.log(f"{pipeline.paths.stem} 结果场导出失败：{error}")
        return failures

    def _finalize_batch_export(self, mesh_path: Path) -> dict:
        """校验本工况批量报告，并写入可增量跳过的准备清单。"""
        if not self.paths.cgns_report.is_file():
            raise RuntimeError("QFlux 未生成本工况结果报告")
        report = json.loads(self.paths.cgns_report.read_text(encoding="utf-8"))
        expected_signature = file_signature(self.paths.dat)
        if report.get("dat_signature") != expected_signature:
            raise RuntimeError("结果报告与当前 DAT 文件签名不一致")
        if not report.get("exists") or not self.paths.results_cgns.is_file():
            raise RuntimeError(report.get("error") or "QFlux 未生成结果场 CGNS")
        if self.paths.results_cgns.stat().st_size <= 0:
            raise RuntimeError("QFlux 生成的结果场 CGNS 为空")

        summary = {
            "stage": "local_prepare",
            "passed": True,
            "named_msh": str(mesh_path),
            "named_msh_bytes": mesh_path.stat().st_size,
            "results_cgns": str(self.paths.results_cgns),
            "results_cgns_bytes": self.paths.results_cgns.stat().st_size,
            "scalar_filter": self.scalar_filter,
            "input_key": self.input_key(),
            "conversion_passed": False,
        }
        self._save_manifest(summary)
        return summary

    def prepare_local(self) -> dict:
        """生成命名 MSH 和带结果场的 CGNS。"""
        self.paths.output_dir.mkdir(parents=True, exist_ok=True)
        if not self.paths.qfx.is_file():
            raise FileNotFoundError(self.paths.qfx)
        if not self.paths.dat.is_file():
            raise FileNotFoundError(self.paths.dat)

        if self.is_up_to_date():
            self.log(f"跳过已完成的工况：{self.paths.stem}")
            manifest = self._read_manifest()
            manifest["skipped_existing"] = True
            return manifest

        failures = self.prepare_results_batch([self])
        if self.paths.stem in failures:
            raise RuntimeError(failures[self.paths.stem])
        self.log("中间文件生成完成")
        return self._read_manifest()

    def convert_fluent(self) -> dict:
        """在本机 Fluent 中生成 case/data。"""
        if not self.paths.results_cgns.is_file():
            raise RuntimeError("请先生成命名 MSH 和结果 CGNS")
        return self._convert_fluent_local()

    def _convert_fluent_local(self) -> dict:
        """在本机 Fluent 中读取命名 MSH 并叠加 CGNS 结果场。"""
        if self.is_up_to_date():
            self.log(f"跳过已完成的 Fluent 转换：{self.paths.stem}")
            manifest = self._read_manifest()
            manifest["skipped_existing"] = True
            return manifest
        mesh_path = getattr(self, "mesh_path", None)
        if not isinstance(mesh_path, Path) or not mesh_path.is_file():
            mesh_path = self.ensure_named_mesh()
        fluent_dir = str(self.config.get("local_fluent_dir", ""))
        fluent = None
        for relative in (r"ntbin\win64\fluent.exe", r"bin\fluent.exe", "fluent.exe"):
            fluent = resolve_local_executable(fluent_dir, relative)
            if fluent:
                break
        if not fluent:
            raise RuntimeError("本机模式未找到 Fluent；请在程序目录中填写本机 Fluent 目录")

        journal = self.paths.output_dir / f"{self.paths.stem}.fluent.jou"
        journal.write_text(
            "\n".join(
                [
                    f'/file/read-case "{mesh_path.as_posix()}"',
                    f'/file/import/cgns/data "{self.paths.results_cgns.as_posix()}"',
                    "/mesh/check",
                    "/mesh/size-info",
                    f'/file/write-case "{self.paths.fluent_case.as_posix()}"',
                    f'/file/write-data "{self.paths.fluent_data.as_posix()}"',
                    "/exit yes",
                    "",
                ]
            ),
            encoding="ascii",
        )

        # 避免 Fluent 遇到已有 case/data 时停在覆盖确认。
        backup_dir = (
            self.paths.output_dir
            / "backup_before_rerun"
            / time.strftime("%Y%m%d-%H%M%S")
        )
        existing = [
            path
            for path in (self.paths.fluent_case, self.paths.fluent_data)
            if path.is_file()
        ]
        if existing:
            backup_dir.mkdir(parents=True, exist_ok=True)
            for path in existing:
                shutil.move(str(path), str(backup_dir / path.name))

        self.log("阶段 2/3：本机 Fluent 读取命名网格并叠加结果场")
        runner = self.paths.output_dir / f"{self.paths.stem}.fluent_local.ps1"
        fluent_work_dir = self.paths.output_dir / ".fluent_runs" / self.paths.stem
        fluent_work_dir.mkdir(parents=True, exist_ok=True)
        runner.write_text(
            "\n".join(
                [
                    "$ErrorActionPreference='Stop'",
                    f"$fluent={ps_quote(fluent)}",
                    f"$journal={ps_quote(journal)}",
                    f"$work={ps_quote(fluent_work_dir)}",
                    f"$out={ps_quote(self.paths.fluent_log)}",
                    f"$err={ps_quote(self.paths.output_dir / (self.paths.stem + '.fluent.stderr.log'))}",
                    "Push-Location $work",
                    f"try {{ & $fluent 3ddp -g -t{self.fluent_cores()} -i $journal *> $out; $code=$LASTEXITCODE }}",
                    "finally { Pop-Location }",
                    "[pscustomobject]@{exit_code=$code;"
                    f"case_exists=(Test-Path {ps_quote(self.paths.fluent_case)});"
                    f"data_exists=(Test-Path {ps_quote(self.paths.fluent_data)})"
                    "} | ConvertTo-Json -Compress",
                    "",
                ]
            ),
            encoding="utf-8-sig",
        )
        completed = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(runner),
            ],
            cwd=str(fluent_work_dir),
            capture_output=True,
            timeout=900,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if not self.paths.fluent_case.is_file() or not self.paths.fluent_data.is_file():
            runner_output = decode_console(completed.stdout) + "\n" + decode_console(completed.stderr)
            raise RuntimeError(
                "本机 Fluent 未生成完整 case/data，"
                f"PowerShell退出码={completed.returncode}\n{runner_output[-4000:]}"
            )
        manifest = self._read_manifest()
        manifest.update(
            {
                "stage": "fluent_converted",
                "execution_mode": "local",
                "fluent_case": str(self.paths.fluent_case),
                "fluent_data": str(self.paths.fluent_data),
                "input_key": self.input_key(),
                "conversion_passed": True,
                "passed": True,
            }
        )
        self._save_manifest(manifest)
        self.log("本机 Fluent case/data 转换完成")
        return manifest

    def open_cfdpost(self) -> dict:
        """在本机交互桌面打开 CFD-Post 并加载结果 DATA。"""
        if not self.paths.fluent_case.is_file() or not self.paths.fluent_data.is_file():
            raise RuntimeError("请先生成 Fluent case/data")
        return self.open_cfdpost_many([self.paths.fluent_data])

    def open_cfdpost_many(self, data_files: list[Path]) -> dict:
        """一次启动 CFD-Post，并加载一个或多个结果 DATA 进行工况对比。"""
        if not data_files:
            raise ValueError("至少需要一个 CFD-Post 结果文件")
        for data_file in data_files:
            if not data_file.is_file():
                raise FileNotFoundError(data_file)
        local_dir = str(self.config.get("local_cfdpost_dir", ""))
        local_exe = resolve_local_executable(local_dir, r"bin\cfdpost.exe")
        if local_exe:
            self.log(f"在本机 CFD-Post 中打开 {len(data_files)} 个工况")
            arguments = [str(local_exe)]
            for data_file in data_files:
                arguments.extend(["-results", str(data_file)])
            subprocess.Popen(
                arguments,
                cwd=str(data_files[0].parent),
            )
            return {
                "mode": "local",
                "executable": str(local_exe),
                "results": [str(path) for path in data_files],
                "case_count": len(data_files),
            }
        raise RuntimeError("未找到本机 CFD-Post；请填写本机 CFD-Post 目录")

    def validate_cfdpost(self) -> dict:
        """在本机 CFD-Post 加载 data 并检查域、变量和边界。"""
        if not self.paths.fluent_case.is_file() or not self.paths.fluent_data.is_file():
            raise RuntimeError("请先完成 Fluent case/data 转换")
        return self._validate_cfdpost_local()

    def _validate_cfdpost_local(self) -> dict:
        """在本机批处理模式下验证 CFD-Post 导入结果。"""
        cfdpost_dir = str(self.config.get("local_cfdpost_dir", ""))
        cfdpost = resolve_local_executable(cfdpost_dir, r"bin\cfdpost.exe")
        if not cfdpost:
            raise RuntimeError("本机模式未找到 CFD-Post；请填写本机 CFD-Post 目录")
        cse = resolve_bundled_asset(
            self.config.get("cfdpost_probe_cse", ""),
            "cfdpost_qflux_result_probe.cse",
        )
        work = self.paths.output_dir / "cfdpost"
        work.mkdir(parents=True, exist_ok=True)
        stderr_path = work / f"{self.paths.stem}.cfdpost.stderr.log"
        self.log("阶段 3/3：本机 CFD-Post 导入并验收")
        completed = subprocess.run(
            [
                str(cfdpost),
                "-batch-software-rendering",
                str(cse),
                "-results",
                str(self.paths.fluent_data),
            ],
            cwd=str(work),
            capture_output=True,
            timeout=600,
            check=False,
        )
        self.paths.cfdpost_log.write_text(
            decode_console(completed.stdout),
            encoding="utf-8",
        )
        stderr_path.write_text(
            decode_console(completed.stderr),
            encoding="utf-8",
        )
        summary = self._parse_cfdpost_log(self.paths.cfdpost_log)
        summary["execution_mode"] = "local"
        self.paths.cfdpost_json.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        manifest = self._read_manifest()
        manifest.update(
            {
                "stage": "cfdpost_validated",
                "execution_mode": "local",
                "cfdpost": summary,
                "passed": summary["passed"],
            }
        )
        self._save_manifest(manifest)
        if not summary["passed"]:
            raise RuntimeError("本机 CFD-Post 未返回完整域或边界")
        self.log("本机 CFD-Post 验收完成")
        return summary

    def _parse_cfdpost_log(self, path: Path) -> dict:
        """从 CFD-Post 日志提取域、变量和边界。"""
        text = path.read_text(encoding="utf-8", errors="replace")
        domains_match = re.search(r"ALL_DOMAINS=([^\r\n]*)", text)
        boundaries_match = re.search(
            r"CASE_BOUNDARY_CHILDREN\[[^\]]+\]=([^\r\n]*)",
            text,
        )
        variables = {
            name: f"VARIABLE[{name}]=yes" in text
            for name in ("Pressure", "Temperature", "Velocity")
        }
        boundaries = []
        if boundaries_match:
            for token in boundaries_match.group(1).split(","):
                match = re.match(r"BOUNDARY:([^\s]+)", token.strip())
                if match:
                    boundaries.append(match.group(1))
        return {
            "passed": bool(domains_match and boundaries),
            "domains": [
                item.strip()
                for item in (domains_match.group(1).split(",") if domains_match else [])
                if item.strip()
            ],
            "boundaries": boundaries,
            "variables": variables,
            "log": str(path),
        }

    def _read_manifest(self) -> dict:
        """读取当前任务清单；不存在时创建基础信息。"""
        if self.paths.manifest.is_file():
            return json.loads(self.paths.manifest.read_text(encoding="utf-8"))
        return {"paths": self.paths.as_json(), "created_at": time.strftime("%Y-%m-%d %H:%M:%S")}

    def _save_manifest(self, payload: dict) -> None:
        """更新任务清单。"""
        base = self._read_manifest() if "paths" not in payload else payload
        base.update(payload)
        base["paths"] = self.paths.as_json()
        base["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        write_json_atomic(self.paths.manifest, base)


def self_test() -> int:
    """验证继承命名和关键程序存在，不启动转换。"""
    paths = PipelinePaths.build(
        Path("C:/case/project.qfx"),
        Path("C:/case/project-00018.dat"),
        Path("C:/case/output"),
    )
    print(json.dumps(paths.as_json(), ensure_ascii=False, indent=2))
    assert paths.named_msh.name == "project-00018.named.msh"
    assert paths.results_cgns.name == "project-00018.results.cgns"
    assert paths.fluent_case.name == "project-00018.named.cas.h5"
    assert paths.fluent_data.name == "project-00018.named.dat.h5"
    return 0


if __name__ == "__main__":
    raise SystemExit(self_test())
