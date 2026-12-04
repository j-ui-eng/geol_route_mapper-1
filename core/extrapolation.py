# -*- coding: utf-8 -*-
"""Draw the parts of a boundary far from every outcrop as dashed lines."""

from qgis.core import (
    QgsFeature,
    QgsGeometry,
    QgsLineSymbol,
    QgsPointXY,
    QgsRuleBasedRenderer,
    QgsVectorLayer,
    QgsWkbTypes,
)


def mark_extrapolation(layer, points, distance):
    """A copy of ``layer`` split at ``distance`` from ``points``.

    The ``near`` attribute is 1 within the distance and 0 beyond it. The distance
    is the user's judgement; it says nothing about the true error.
    """
    reach = QgsGeometry.unaryUnion(
        [QgsGeometry.fromPointXY(QgsPointXY(x, y)).buffer(distance, 32) for x, y in points]
    )
    result = QgsVectorLayer(
        f"MultiLineString?crs={layer.crs().authid()}&field=near:integer", layer.name(), "memory"
    )
    features = []
    for source in layer.getFeatures():
        for near, part in (
            (1, source.geometry().intersection(reach)),
            (0, source.geometry().difference(reach)),
        ):
            if part.isEmpty() or part.type() != QgsWkbTypes.LineGeometry:
                continue
            part.convertToMultiType()
            feature = QgsFeature(result.fields())
            feature.setGeometry(part)
            feature.setAttributes([near])
            features.append(feature)
    result.dataProvider().addFeatures(features)
    result.updateExtents()

    root = QgsRuleBasedRenderer.Rule(None)
    for label, expression, style in (
        (f"露頭から {distance:.0f} m 以内", '"near" = 1', "solid"),
        (f"{distance:.0f} m より遠い（外挿）", '"near" = 0', "dash"),
    ):
        symbol = QgsLineSymbol.createSimple(
            {"color": "#D32F2F", "width": "0.85" if style == "solid" else "0.5", "line_style": style}
        )
        rule = QgsRuleBasedRenderer.Rule(symbol)
        rule.setFilterExpression(expression)
        rule.setLabel(label)
        root.appendChild(rule)
    result.setRenderer(QgsRuleBasedRenderer(root))
    return result
