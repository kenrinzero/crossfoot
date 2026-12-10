"""Write and read the dataset's Parquet files.

One writer for every table, so the settings are the same everywhere and a
rebuild gives the same bytes: zstd compression, row groups of 50 records, and
the column types the Hugging Face Hub needs to show images as images.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path


ROW_GROUP_SIZE = 50
COMPRESSION = "zstd"
# Name of the list type in the Hugging Face column description ("List" since datasets 4).
LIST_TYPE = "List"


def image_type():
    """Arrow type of one embedded image: its PNG bytes and its file name."""
    import pyarrow as pa

    return pa.struct([("bytes", pa.binary()), ("path", pa.string())])


def _feature(arrow_type, image: bool = False):
    import pyarrow.types as types

    if image:
        if types.is_list(arrow_type):
            return {"feature": {"_type": "Image"}, "_type": LIST_TYPE}
        return {"_type": "Image"}
    if types.is_list(arrow_type):
        return {"feature": _feature(arrow_type.value_type), "_type": LIST_TYPE}
    if types.is_struct(arrow_type):
        return {field.name: _feature(field.type) for field in arrow_type}
    names = {"large_string": "string", "double": "float64", "float": "float32"}
    name = str(arrow_type)
    return {"dtype": names.get(name, name), "_type": "Value"}


def features(schema, image_columns=()) -> dict:
    """The Hugging Face description of every column of an Arrow schema."""
    unknown = set(image_columns) - set(schema.names)
    if unknown:
        raise ValueError(f"Image columns not in the schema: {sorted(unknown)}")
    return {field.name: _feature(field.type, field.name in image_columns) for field in schema}


def write(rows: list[dict], schema, path: Path, image_columns=()) -> dict:
    """Write records to one Parquet file. Returns its name, record count, size and SHA-256.

    Every record must have exactly the schema's columns, so a misspelt key
    cannot turn into a silent empty column.
    """
    import pyarrow as pa
    import pyarrow.parquet as pq

    names = set(schema.names)
    for number, row in enumerate(rows):
        if set(row) != names:
            raise ValueError(f"Record {number}: columns differ from the schema: "
                             f"missing {sorted(names - set(row))}, unknown {sorted(set(row) - names)}")
    described = features(schema, image_columns)
    metadata = {"info": {"features": described}, "dataset_info": {"features": described}}
    table = pa.Table.from_pylist(rows, schema=schema)
    table = table.replace_schema_metadata({"huggingface": json.dumps(metadata, sort_keys=True)})
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path, compression=COMPRESSION, row_group_size=ROW_GROUP_SIZE, use_dictionary=False)
    data = path.read_bytes()
    return {"file": path.name, "records": table.num_rows, "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest()}


def read(path: Path) -> list[dict]:
    """Every record of one Parquet file as plain Python values."""
    import pyarrow.parquet as pq

    return pq.read_table(Path(path)).to_pylist()
