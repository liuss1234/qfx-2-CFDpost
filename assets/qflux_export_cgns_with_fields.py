# -*- coding: utf-8 -*-
"""用 QFlux 原生 API 将一个或多个 DAT 结果场导出为 CGNS/HDF5。"""
from __future__ import annotations

from pathlib import Path
import json
import os
import sys
import traceback

# 可调参数：保持 SI 单位；ScalarDataMethod=3 表示单元场导出。
QFLUX_DIR = Path(os.environ.get("QFLUX_DIR", r"C:\Program Files\TenFong\QFLUX"))
SCALAR_DATA_METHOD = 3
# 单工况兼容模式的默认路径；批量模式通过 QFLUX_BATCH_JOBS 覆盖。
CASE_FILE = Path(os.environ.get("QFLUX_CASE_FILE", ""))
DATA_FILE = Path(os.environ.get("QFLUX_DATA_FILE", ""))
OUTPUT_CGNS = Path(os.environ.get("QFLUX_OUTPUT_CGNS", ""))


def file_signature(path: Path) -> dict:
    """返回与主程序一致的轻量文件签名。"""
    stat = path.stat()
    return {
        "path": str(path.resolve()),
        "bytes": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
    }


def parse_scalar_filter(value) -> list[str]:
    """兼容逗号字符串和 JSON 数组两种字段过滤写法。"""
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [item.strip() for item in str(value or "").split(",") if item.strip()]


def load_jobs() -> tuple[Path, list[dict], list[str]]:
    """读取单工况或同一 QFX 多 DAT 批量任务。"""
    batch_text = os.environ.get("QFLUX_BATCH_JOBS", "").strip()
    if batch_text:
        batch = json.loads(batch_text)
        case_file = Path(batch["qfx"])
        jobs = list(batch.get("jobs", []))
        scalar_filter = parse_scalar_filter(batch.get("scalar_filter", ""))
        if not jobs:
            raise ValueError("QFLUX_BATCH_JOBS 未包含任何 DAT 任务")
        return case_file, jobs, scalar_filter

    if not CASE_FILE.is_file():
        raise FileNotFoundError(CASE_FILE)
    if not DATA_FILE.is_file():
        raise FileNotFoundError(DATA_FILE)
    return (
        CASE_FILE,
        [
            {
                "dat": str(DATA_FILE),
                "output": str(OUTPUT_CGNS),
                "report": str(OUTPUT_CGNS.with_suffix(".json")),
            }
        ],
        parse_scalar_filter(os.environ.get("QFLUX_SCALAR_FILTER", "")),
    )


def collect_model_fields(model, scalar_filter: list[str]) -> tuple[list[dict], list[dict]]:
    """读取当前 DAT 的 Zone、边界和 ScalarID；批量任务逐个 DAT 调用。"""
    zones = [
        {
            "id": model.qxZoneMng[index].id,
            "name": model.qxZoneMng[index].name,
            "cells": model.qxZoneMng[index].cellCount,
            "nodes": model.qxZoneMng[index].pointCount,
            "surfaces": [
                {
                    "name": model.qxZoneMng[index].surface(surface).name,
                    "faces": model.qxZoneMng[index].surface(surface).count,
                }
                for surface in range(model.qxZoneMng[index].surfaceCount)
            ],
        }
        for index in range(len(model.qxZoneMng))
    ]
    all_scalars = [
        {
            "id": model.scalarMng[index].id,
            "name": model.scalarMng[index].name,
            "field": model.scalarMng[index].fieldName,
        }
        for index in range(len(model.scalarMng))
    ]
    scalars = (
        [
            scalar
            for scalar in all_scalars
            if scalar["field"] in scalar_filter or scalar["name"] in scalar_filter
        ]
        if scalar_filter
        else all_scalars
    )
    if not scalars:
        raise RuntimeError("QFLUX_SCALAR_FILTER 未匹配任何 QFlux 变量")
    return zones, scalars


def write_report(path: Path, payload: dict) -> None:
    """原子写入单工况报告，避免中断后留下半份 JSON。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    case_file, jobs, scalar_filter = load_jobs()
    if not case_file.is_file():
        raise FileNotFoundError(case_file)

    sys.path.insert(0, str(QFLUX_DIR))
    cookie = os.add_dll_directory(str(QFLUX_DIR))
    from qfxPyApi import qxapp, qxcmd
    from qfxPyApi.qxmod.runtime import getActiveModel

    qxapp.initialize()
    # 同一 QFX 无论包含多少个 DAT，都只在任务开始时打开一次。
    case_parameter = qxcmd.ICmdOpenCaseParameter()
    case_parameter.caseFile = str(case_file)
    case_parameter.onlyLoadCase = False
    qxcmd.ICmdOpenCase(case_parameter)

    # 保留命令参数对象，兼容部分 QFlux 版本对对象生命周期的要求。
    keep_alive = [case_parameter]
    reports = []
    for job_index, job in enumerate(jobs):
        data_file = Path(job["dat"])
        output_cgns = Path(job["output"])
        report_file = Path(job.get("report") or output_cgns.with_suffix(".json"))
        temporary_cgns = output_cgns.with_name(
            f"{output_cgns.stem}.tmp-{os.getpid()}-{job_index}.cgns"
        )
        report = {
            "case": str(case_file),
            "data": str(data_file),
            "output": str(output_cgns),
            "report": str(report_file),
            "scalar_data_method": SCALAR_DATA_METHOD,
            "exists": False,
        }
        try:
            if not data_file.is_file():
                raise FileNotFoundError(data_file)
            output_cgns.parent.mkdir(parents=True, exist_ok=True)
            dat_signature = file_signature(data_file)

            data_parameter = qxcmd.ICmdOpenDataParameter()
            data_parameter.dataFile = str(data_file)
            qxcmd.ICmdOpenData(data_parameter)
            keep_alive.append(data_parameter)
            model = getActiveModel()
            zones, scalars = collect_model_fields(model, scalar_filter)

            export = qxcmd.ICmdExportFileParameter()
            export.FileType = qxcmd.fileTypeEnum.cgns_HDF5
            export.FilePath = str(temporary_cgns)
            export.Zones = [zone["name"] for zone in zones]
            export.ScalarIDs = [scalar["id"] for scalar in scalars]
            export.ScalarDataMethod = SCALAR_DATA_METHOD
            qxcmd.ICmdExportFile(export)
            keep_alive.append(export)
            if not temporary_cgns.is_file() or temporary_cgns.stat().st_size <= 0:
                raise RuntimeError("QFlux 未生成有效 CGNS 文件")
            os.replace(temporary_cgns, output_cgns)

            report.update(
                {
                    "dat_signature": dat_signature,
                    "zones": zones,
                    "scalars": scalars,
                    "all_scalar_count": len(model.scalarMng),
                    "selected_scalar_count": len(scalars),
                    "exists": output_cgns.is_file(),
                    "bytes": output_cgns.stat().st_size if output_cgns.is_file() else 0,
                }
            )
        except Exception:
            report["error"] = traceback.format_exc()
        finally:
            temporary_cgns.unlink(missing_ok=True)
        write_report(report_file, report)
        reports.append(report)

    summary = {
        "case": str(case_file),
        "job_count": len(jobs),
        "success_count": sum(1 for report in reports if report.get("exists")),
        "failure_count": sum(1 for report in reports if not report.get("exists")),
        "reports": reports,
    }
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    cookie.close()


if __name__ == "__main__":
    try:
        main()
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(0)
    except Exception:
        traceback.print_exc()
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(1)
