# GeolRouteMapper（日本語版）

**GeolRouteMapper** は、地質踏査向けのベースマップ自動生成、地層等高線・地質境界線（$\Delta Z = 0$）のモデリング、複数仮説の排他的比較、および自作スマホ地図アプリ向けオフライン出力を一体化した **QGIS 3.28 LTR 以降** 対応プラグインです。

[English README (README.md)](README.md)

## 主な機能

1. **調査用ベースマップ自動生成（`core/basemap_generator.py`）**
   - 地理座標系（度単位）の DEM を入力した場合、自動で最寄りの WGS 84 UTM 投影座標系へ再投影します（`ensure_projected_dem()`）。
   - **等高線**（`gdal:contour` + `QgsRuleBasedRenderer` による 50m 計曲線／10m 主曲線スタイル）、**陰影起伏**（`gdal:hillshade`、不透明度 40%）、**沢・水系**（GRASS `r.fill.dir` → `r.watershed` → `r.to.vect`、窪地埋め済み DEM キャッシュ対応）、**道路**（Overpass API 取得、失敗時はミラーを再試行し、さらに失敗したらローカルの GeoJSON / GML / GeoPackage / Shapefile / FlatGeobuf を選択。DEM 範囲で切り出し、DEM の座標系に変換）を生成します。沢は傾斜の緩い平野部を除外でき（既定 2°）、等高線には標高ラベルを一定間隔で表示します（計曲線のみ／全等高線／なし）。
   - `Basemap` グループに、上から道路、沢、等高線、陰影起伏の順で登録します。沢と道路の配色と不透明度は生成後も変えられます。

2. **地質構造モデリング・仮説比較（`core/structure_modeler.py`）**
   - **平面モデル（単斜構造）**: 基準露頭 $(x_0, y_0, z_0)$ と右手法則（RHR：傾斜方向を右手に見て北 0° 時計回り `0–360°`、傾斜角 `0–90°`）の走向・傾斜から地層標高ラスタ $Z_{\text{stratum}}$ を生成します（水平・垂直層のガード付き）。
   - **曲面モデル（褶曲・複数露頭）**: 各露頭の走向・傾斜（法線ベクトル勾配）を制約に組み込んだ**傾斜制約付き加重最小二乗補間**（`create_dip_constrained_stratum_raster`）と、座標ベースの `scipy.interpolate.Rbf`（`thin_plate`, `multiquadric`, `cubic`, `linear`）を選択できます。
   - 地層等高線および地質境界線（$\Delta Z = Z_{\text{terrain}} - Z_{\text{stratum}} = 0$）を作図し、2 点測線に沿った断面データ抽出関数（`extract_cross_section_profile()`）も備えています。
   - 選択中の仮説の**断面プロファイル**（地表・地層面・ΔZ=0 の交点）を、測線の 2 点（座標入力または地図上クリック）から Matplotlib で表示し、CSV に保存できます。
   - 実行ごとに `Trial_NN_<model name>` グループを作成し、ラジオボタンによる排他的表示切替と `geol_trials/trial_NN.json` への自動保存・再読込（再描画）を行います。

3. **スマホ地図アプリ向け二段出力（`core/exporter.py`）**
   - **ベクタ一括出力**: 表示中のベクタレイヤを `EPSG:4326`（UTF-8）の **GeoJSON** または **FlatGeobuf** へ出力します（`QgsVectorFileWriter.writeAsVectorFormatV3` 使用）。出力時に `stroke_color`, `stroke_width`, `stratum_name` 属性を自動付与します。
   - **オフライン MBTiles 出力**: 表示中の背景・境界レイヤを `native:tilesxyzmbtiles` / `qgis:tilesxyzmbtiles` により単一の `.mbtiles`（デフォルト Z12–Z17）へ出力します。

## 使い方：DEM の追加からベースマップ生成まで

プラグインのパネル（タブ `1. ベースマップ`）の **「使い方 / DEM の追加方法」** ボタンからも、同じ手順を表示できます。

1. **DEM を入手する**: 国土地理院「基盤地図情報 数値標高モデル」（日本国内、5 m / 10 m。JPGIS（GML）形式のため GeoTIFF へ変換が必要）、または JAXA ALOS AW3D30、Copernicus DEM（GeoTIFF）など。複数タイルは「仮想ラスタの構築」で 1 枚にまとめます。
2. **QGIS に追加する**: メニュー **レイヤ → レイヤを追加 → ラスタレイヤを追加**（`Ctrl+Shift+R`）で DEM を追加し、レイヤのプロパティで座標系と値の範囲を確認します。
3. **座標系**: 地理座標系（度）の DEM は UTM へ自動変換されます。事前の変換は不要です。
4. **生成**: 「入力DEM」で追加した DEM を選び、間隔・沢の閾値・平地除外の傾斜閾値・標高ラベルを設定して「ベースマップを生成」を押します。

## 調査で地層モデルを使うときの確認事項

- **磁気偏角**: 走向を磁北基準で記録した場合は「磁気偏角 (西偏)」に国土地理院の値を入力します。クリノメーターで補正済みなら 0 のままにします。投影座標の真北とのずれ（子午線収差角）は自動で補正します。
- **露頭と地層面の差**: 作図した試行の `Outcrops_*` レイヤの `misfit_m` は、露頭標高から地層面の標高を引いた値です。0.5 m 以上の差は仮説の一覧にも表示します。
- **入力の保存**: 露頭などの入力は QGIS プロジェクトに保存されます。プロジェクトを保存してから閉じてください。
- **結果の保存先**: `<プロジェクト名>_geol/` に保存します。断面用の地層面ラスタも含むため、試行を重ねると容量が増えます。

道路の取得元: OpenStreetMap に失敗した場合は、国土地理院ベクトルタイル（試験公開、日本国内のみ）を使います。地図を共有するときは出典を明記してください。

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
- `core/basemap_generator.py` — 等高線・陰影起伏・GRASS 水系・Overpass/ローカル道路生成・グループ登録
- `core/structure_modeler.py` — RHR 法線変換・平面／傾斜制約付き／RBF モデル・$\Delta Z = 0$ 抽出・断面プロファイル・試行 JSON 永続化
- `core/exporter.py` — 属性付き GeoJSON / FlatGeobuf 出力・MBTiles 出力
- `core/utils.py` — ログ・メッセージバー通知・Processing アルゴリズム解決・UTM 自動再投影
- `ui/profile_dialog.py`, `core/profile_plot.py` — 断面プロファイルの表示・CSV 出力
- `ui/guide.py` — DEM の追加方法ガイドダイアログ
- `icons/icon.svg` — プラグインアイコン
- `ui/main_dock.py` — 3 タブ構成ドック UI（`1. ベースマップ` / `2. 地層モデル` / `3. 出力`）
- `tests/` — 単体テスト（`test_stream_mask.py`: 平地の沢除外、`test_contour_labels.py`: 標高ラベル、`test_roads.py`: 道路取得とフォールバック、`test_exporter_fields.py`: フィールド生成）
- `tests/test_structure_modeler.py` — 単体テスト（V 字谷の法則、傾斜制約付き断面、UTM 連続再投影、ベクタ/MBTiles 出力、JSON ラウンドトリップ）
- `reinstall.bat`, `reinstall.ps1` — テスト・デプロイ・ZIP パッケージ化スクリプト

## ライセンス

MIT License。[LICENSE](LICENSE) を参照してください。

## 追加機能: 地層モデリング

- 走向・傾斜は `N30E 50W` 形式でも入力できます（偏角は補正済みの値を入力）。
- ベースマップ、地層モデル、MBTiles 出力は、地図のドラッグ、数値、現在の表示範囲で処理範囲を限定できます。沢は範囲内だけで集水を計算するため、範囲の端では全域の結果と変わります。
- 点レイヤの選択地物から露頭データを読み込めます。標高がない点は DEM から取得します。
- 露頭は地図クリックでも指定でき、標高は DEM のセル値が入ります。
- ベースマップ、作図結果、試行 JSON は、プロジェクトの隣の `<プロジェクト名>_geol/` に保存します（未保存のプロジェクトではプラグインの保存フォルダ）。作り直しても以前のファイルは上書きせず、地図から外しても残ります。
- 入力 DEM はパネル上部で 1 回だけ選びます。陰影起伏、画像、タイル地図は候補に出ません。
- パネル下の「レビュー記録」で、画面の画像、入力値、レイヤ一覧、直近のメッセージを `<プロジェクト名>_geol/review/<日時>/` に保存できます。画像には地図やファイル名も写ります。
- 地形等高線は黒、沢筋は青、道路は赤で描きます（沢筋と道路の透明度は 10%）。
- モデルはプルダウンで選びます。試行は `Model_<名前>` グループにまとまり、モデルごとの保持数（初期値 5、0 は無制限）を超えた古い試行は地図から外れます。「残す」を付けた試行と JSON は残ります。
- 露頭の位置は緯度経度（十進度または度分秒、「緯度, 経度」の貼り付け可）で入力します。「座標の入力」で DEM の座標系 (m) に切り替えられます。
- 2 点間の局所補間（曲がり方を調整可能）と、勾配条件付き RBF を選べます。
- 描いた線を地層等高線として使えます。
- 矩形範囲、標高の上限・下限、地形等高線との交点出力を指定できます。
