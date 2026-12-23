"""Data and spreadsheet converters (CSV, TSV, XLSX, XLS, JSON, YAML, XML, Parquet, HTML, MD)."""

from __future__ import annotations

import html as html_lib
import json
import threading
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from ..engines import detect_engines
from .graph import ConversionGraph, ProgressCallback

DATA_SRC_FORMATS = ["csv", "tsv", "xlsx", "xls", "json", "yaml", "xml"]
DATA_DST_FORMATS = ["csv", "tsv", "xlsx", "json", "yaml", "xml", "html", "md"]


def _dict_to_xml(tag: str, data: Any) -> ET.Element:
    elem = ET.Element(tag)
    if isinstance(data, dict):
        for k, v in data.items():
            safe_k = str(k).replace(" ", "_")
            if not safe_k or safe_k[0].isdigit():
                safe_k = f"item_{safe_k}"
            elem.append(_dict_to_xml(safe_k, v))
    elif isinstance(data, list):
        for item in data:
            elem.append(_dict_to_xml("row", item))
    elif data is not None:
        elem.text = str(data)
    return elem


def _xml_to_obj(elem: ET.Element) -> Any:
    children = list(elem)
    if not children:
        return elem.text or ""
    if len({c.tag for c in children}) == 1 and len(children) > 1:
        return [_xml_to_obj(c) for c in children]
    res: dict[str, Any] = {}
    for c in children:
        val = _xml_to_obj(c)
        if c.tag in res:
            if not isinstance(res[c.tag], list):
                res[c.tag] = [res[c.tag]]
            res[c.tag].append(val)
        else:
            res[c.tag] = val
    return res


def _is_tabular_obj(obj: Any) -> bool:
    if isinstance(obj, list) and len(obj) > 0 and all(isinstance(x, dict) for x in obj):
        return True
    if isinstance(obj, dict) and obj and all(isinstance(v, list) for v in obj.values()):
        return False
    return False


def _df_to_markdown(df: Any) -> str:
    cols = [str(c) for c in df.columns]
    header = "| " + " | ".join(cols) + " |"
    sep = "| " + " | ".join("---" for _ in cols) + " |"
    rows = []
    for _, row in df.iterrows():
        cells = [str("" if v is None else v).replace("|", "\\|").replace("\n", " ") for v in row.tolist()]
        rows.append("| " + " | ".join(cells) + " |")
    return "\n".join([header, sep] + rows) + "\n"


def _df_to_html(df: Any, title: str) -> str:
    table = df.to_html(index=False, border=0, classes="data-table")
    safe_title = html_lib.escape(title)
    return (
        f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>{safe_title}</title>"
        "<style>body{font-family:'Segoe UI',sans-serif;padding:24px;color:#18211d;}"
        "table{border-collapse:collapse;width:100%;font-size:10pt;}"
        "th,td{border:1px solid #cbd5d0;padding:6px 10px;text-align:left;}"
        "th{background:#edf3f0;font-weight:600;}</style></head>"
        f"<body><h1>{safe_title}</h1>{table}</body></html>"
    )


def _convert_structured_direct(src: Path, dst: Path, src_ext: str, dst_ext: str) -> bool:
    """Handle nested JSON <-> YAML <-> XML faithfully without forcing tabular flattening."""
    if src_ext not in ("json", "yaml", "xml") or dst_ext not in ("json", "yaml", "xml"):
        return False

    import yaml  # type: ignore

    text = src.read_text(encoding="utf-8-sig")
    if src_ext == "json":
        obj = json.loads(text)
    elif src_ext == "yaml":
        obj = yaml.safe_load(text)
    else:
        root = ET.fromstring(text)
        obj = _xml_to_obj(root)

    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst_ext == "json":
        dst.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")
    elif dst_ext == "yaml":
        dst.write_text(yaml.safe_dump(obj, allow_unicode=True, sort_keys=False), encoding="utf-8")
    else:
        root = _dict_to_xml("root", obj)
        ET.indent(root, space="  ")
        ET.ElementTree(root).write(str(dst), encoding="utf-8", xml_declaration=True)
    return True


def _data_convert(
    src: Path,
    dst: Path,
    src_ext: str,
    dst_ext: str,
    options: dict[str, Any],
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> Path:
    progress_cb(25.0, f"Reading {src_ext.upper()}")
    if _convert_structured_direct(src, dst, src_ext, dst_ext):
        progress_cb(95.0, "Done")
        return dst

    import pandas as pd  # type: ignore
    import yaml  # type: ignore

    if src_ext == "csv":
        df = pd.read_csv(str(src))
    elif src_ext == "tsv":
        df = pd.read_csv(str(src), sep="\t")
    elif src_ext in ("xlsx", "xls"):
        df = pd.read_excel(str(src))
    elif src_ext == "parquet":
        df = pd.read_parquet(str(src))
    elif src_ext == "json":
        raw = json.loads(src.read_text(encoding="utf-8-sig"))
        df = pd.json_normalize(raw) if isinstance(raw, (list, dict)) else pd.DataFrame([{"value": raw}])
    elif src_ext == "yaml":
        raw = yaml.safe_load(src.read_text(encoding="utf-8-sig"))
        df = pd.json_normalize(raw) if isinstance(raw, (list, dict)) else pd.DataFrame([{"value": raw}])
    elif src_ext == "xml":
        root = ET.fromstring(src.read_text(encoding="utf-8-sig"))
        obj = _xml_to_obj(root)
        df = pd.json_normalize(obj) if isinstance(obj, (list, dict)) else pd.DataFrame([{"value": obj}])
    else:
        raise ValueError(f"Unsupported data input format: .{src_ext}")

    progress_cb(65.0, f"Writing {dst_ext.upper()}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst_ext == "csv":
        df.to_csv(str(dst), index=False, encoding="utf-8-sig")
    elif dst_ext == "tsv":
        df.to_csv(str(dst), sep="\t", index=False, encoding="utf-8")
    elif dst_ext == "xlsx":
        df.to_excel(str(dst), index=False, engine="openpyxl")
    elif dst_ext == "parquet":
        df.to_parquet(str(dst), index=False)
    elif dst_ext == "json":
        dst.write_text(df.to_json(orient="records", indent=2, force_ascii=False), encoding="utf-8")
    elif dst_ext == "yaml":
        records = json.loads(df.to_json(orient="records", force_ascii=False))
        dst.write_text(yaml.safe_dump(records, allow_unicode=True, sort_keys=False), encoding="utf-8")
    elif dst_ext == "xml":
        records = json.loads(df.to_json(orient="records", force_ascii=False))
        root = _dict_to_xml("records", records)
        ET.indent(root, space="  ")
        ET.ElementTree(root).write(str(dst), encoding="utf-8", xml_declaration=True)
    elif dst_ext == "html":
        dst.write_text(_df_to_html(df, src.stem), encoding="utf-8")
    elif dst_ext == "md":
        dst.write_text(_df_to_markdown(df), encoding="utf-8")
    else:
        raise ValueError(f"Unsupported data output format: .{dst_ext}")

    progress_cb(95.0, "Done")
    return dst


def register_data_converters(graph: ConversionGraph) -> None:
    eng = detect_engines()
    if not (eng["pandas"] and eng["pyyaml"]):
        return
    srcs = list(DATA_SRC_FORMATS)
    dsts = list(DATA_DST_FORMATS)
    if eng["pyarrow"]:
        srcs.append("parquet")
        dsts.append("parquet")
    graph.register(
        srcs,
        dsts,
        _data_convert,
        engine="Pandas / PyYAML",
        weight=2,
        category="data",
    )
