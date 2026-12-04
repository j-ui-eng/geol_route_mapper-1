# -*- coding: utf-8 -*-
"""Source credit of downloaded roads, kept on the layer and in exports.

OSM: https://www.openstreetmap.org/copyright (credit and ODbL).
GSI: https://github.com/gsi-cyberjapan/gsimaps-vector-experiment (source statement).
"""

import sqlite3
from contextlib import closing

CREDITS = {
    "Roads_OSM": "© OpenStreetMap contributors (ODbL) https://www.openstreetmap.org/copyright",
    "Roads_GSI": "国土地理院ベクトルタイル提供実験 "
    "https://github.com/gsi-cyberjapan/gsimaps-vector-experiment",
}


def set_credit(layer):
    """Record the credit in the layer metadata; other layers are left alone."""
    credit = CREDITS.get(layer.name())
    if credit:
        metadata = layer.metadata()
        metadata.setRights([credit])
        layer.setMetadata(metadata)


def credit_of(layer):
    """The recorded credit, or an empty string."""
    return "; ".join(layer.metadata().rights())


def credits_of(layers):
    """Distinct credits of ``layers`` in order."""
    return list(dict.fromkeys(filter(None, (credit_of(layer) for layer in layers))))


def write_mbtiles_attribution(path, credits):
    """Store the credits under the ``attribution`` key of an MBTiles file."""
    if not credits:
        return
    with closing(sqlite3.connect(path)) as database, database:
        database.execute("DELETE FROM metadata WHERE name = 'attribution'")
        database.execute(
            "INSERT INTO metadata (name, value) VALUES ('attribution', ?)",
            ("; ".join(credits),),
        )
