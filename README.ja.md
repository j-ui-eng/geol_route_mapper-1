# GeolRouteMapper（日本語版）

**GeolRouteMapper** は、地質踏査向けのベースマップ自動生成、地層等高線・地質境界線（$\Delta Z = 0$）のモデリング、複数仮説の排他的比較、および自作スマホ地図アプリ向けオフライン出力を一体化した **QGIS 3.28 LTR 以降** 対応プラグインです。

[English README (README.md)](README.md)

## 主な機能

1. **調査用ベースマップ自動生成（`core/basemap_generator.py`）**
   - 地理座標系（度単位）の DEM を入力した場合、自動で最寄りの WGS 84 UTM 投影座標系へ再投影します（`ensure_projected_dem()`）。
   - **等高線**（`gdal:contour` + `QgsRuleBasedRenderer` による 50m 計曲線／10m 主曲線スタイル）、**陰影起伏**（`gdal:hillshade`、不透明度 40%）、**沢・水系**（GRASS `r.fill.dir` → `r.watershed` → `r.to.vect`、窪地埋め済み DEM キャッシュ対応）、**道路**（Overpass API タイムアウト 15 秒＋ローカル GeoJSON/GML フォールバック）を生成します。
   - 「`ベースマップ_等高線のみ`」と「`ベースマップ_沢・道入り`」の 2 グループをレイヤパネルに登録します。

2. **地質構造モデリング・仮説比較（`core/structure_modeler.py`）**
   - **平面モデル（単斜構造）**: 基準露頭 $(x_0, y_0, z_0)$ と右手法則（RHR：傾斜方向を右手に見て北 0° 時計回り `0–360°`、傾斜角 `0–90°`）の走向・傾斜から地層標高ラスタ $Z_{\text{stratum}}$ を生成します（水平・垂直層のガード付き）。
   - **曲面モデル（褶曲・複数露頭）**: 各露頭の走向・傾斜（法線ベクトル勾配）を制約に組み込んだ**傾斜制約付き加重最小二乗補間**（`create_dip_constrained_stratum_raster`）と、座標ベースの `scipy.interpolate.Rbf`（`thin_plate`, `multiquadric`, `cubic`, `linear`）を選択できます。
   - 地層等高線および地質境界線（$\Delta Z = Z_{\text{terrain}} - Z_{\text{stratum}} = 0$）を作図し、2 点測線に沿った断面データ抽出関数（`extract_cross_section_profile()`）も備えています。
   - 実行ごとに `試行_NN_<モデル名>` グループを作成し、ラジオボタンによる排他的表示切替と `geol_trials/trial_NN.json` への自動保存・再読込（再描画）を行います。

3. **スマホ地図アプリ向け二段出力（`core/exporter.py`）**
   - **ベクタ一括出力**: 表示中のベクタレイヤを `EPSG:4326`（UTF-8）の **GeoJSON** または **FlatGeobuf** へ出力します（`QgsVectorFileWriter.writeAsVectorFormatV3` 使用）。出力時に `stroke_color`, `stroke_width`, `stratum_name` 属性を自動付与します。
   - **オフライン MBTiles 出力**: 表示中の背景・境界レイヤを `native:tilesxyzmbtiles` / `qgis:tilesxyzmbtiles` により単一の `.mbtiles`（デフォルト Z12–Z17）へ出力します。

## 動作環境

- **QGIS**: 3.28 LTR 以降（QGIS 3.44.15 LTR / PyQt5 / GDAL / GRASS / NumPy / SciPy バンドル環境で動作確認済み）

## インストール方法

### クイックインストール＆テスト（Windows）

`reinstall.bat`（または `reinstall.ps1`）を実行すると、単体テスト実行・QGIS プラグインフォルダへの配備・配布用 ZIP の生成を一括で行います。

```powershell
.\reinstall.ps1
# プロファイル指定やテストスキップも可能
.\reinstall.ps1 -Profile my_profile
.\reinstall.ps1 -SkipTests
```

- 配備先: `%APPDATA%\QGIS\QGIS3\profiles\<Profile>\python\plugins\geol_route_mapper`
- ZIP 出力先: `dist/geol_route_mapper.zip`

### ZIP からのインストール（全 OS 共通）

1. QGIS メニューの **プラグイン → プラグインの管理とインストール… → ZIP からインストール** を開きます。
2. `dist/geol_route_mapper.zip` を選択してインストールします。
3. **GeolRouteMapper** を有効化し、プラグインメニューまたはツールバーアイコンからパネルを開きます。

## 単体テスト

```powershell
& "C:\Program Files\QGIS 3.44.15\bin\python-qgis-ltr.bat" -m unittest discover -s tests -v
```

## ファイル構成

- `__init__.py`, `plugin_main.py` — QGIS プラグインエントリーポイント・ドック管理
- `core/basemap_generator.py` — 等高線・陰影起伏・GRASS 水系・Overpass/ローカル道路生成・2 グループ登録
- `core/structure_modeler.py` — RHR 法線変換・平面／傾斜制約付き／RBF モデル・$\Delta Z = 0$ 抽出・断面プロファイル・試行 JSON 永続化
- `core/exporter.py` — 属性付き GeoJSON / FlatGeobuf 出力・MBTiles 出力
- `core/utils.py` — ログ・メッセージバー通知・Processing アルゴリズム解決・UTM 自動再投影
- `ui/main_dock.py` — 3 タブ構成ドック UI（`1. ベースマップ生成` / `2. 地層等高線・境界線試行` / `3. アプリ出力`）
- `tests/test_structure_modeler.py` — 単体テスト（V 字谷の法則、傾斜制約付き断面、UTM 連続再投影、ベクタ/MBTiles 出力、JSON ラウンドトリップ）
- `reinstall.bat`, `reinstall.ps1` — テスト・デプロイ・ZIP パッケージ化スクリプト
