# GeolRouteMapper TODO

今後の実機検証・機能改善タスク一覧。

## 1. QGIS 実機 GUI での動作確認（最優先）
- [ ] **MBTiles 出力の実機検証**: `native:tilesxyzmbtiles`（ヘッドレス単体テストではモック検証）を QGIS Desktop 実機で実行し、表示中レイヤが Z12–Z17 の `.mbtiles` として正常に出力されることを確認する。
- [ ] **ベースマップ2グループ生成の確認**: 実DEMを入力し、「ベースマップ_等高線のみ」と「ベースマップ_沢・道入り」（陰影起伏不透明度40%・沢・OSM/ローカル道路・等高線）が独立レイヤとして正しく描画されることを確認する。
- [ ] **露頭・試行グループ切替と JSON 復元**: 平面モデルおよび傾斜制約付き曲面モデルで `試行_NN_<モデル名>` を複数作成し、ラジオボタンによる排他表示切替と `geol_trials/trial_NN.json` からの再読込・再描画を確認する。
- [ ] **GeoJSON / FlatGeobuf 出力確認**: 出力された `.geojson` / `.fgb` に `stroke_color`, `stroke_width`, `stratum_name` 属性が付与され、`EPSG:4326` でスマホ地図アプリへ読み込めることを確認する。

## 2. コード品質・互換性改善
- [ ] **QgsField コンストラクタの非推奨警告解消**: `core/exporter.py` の `QVariant.String` / `QVariant.Double` 指定を `QMetaType.Type`（QGIS 3.38+ / 4.x 対応、3.28 フォールバック付き）へ移行し、`DeprecationWarning` を解消する。
- [ ] **Overpass API オフラインフォールバック実機確認**: ネットワーク遮断環境で `fetch_osm_roads()` が15秒タイムアウト後にローカルファイル選択ダイアログへフォールバックすることを確認する。
- [ ] **断面プロファイル可視化 UI（拡張案）**: `core/structure_modeler.py` の `extract_cross_section_profile()` を利用し、2点指定による地形・地層断面図プレビュー（または CSV 出力）を Tab 2 に追加する。

## 3. リリース・配布準備
- [ ] **プラグインアイコン追加**: `metadata.txt` の `icon=` に専用アイコン画像を設定する。
- [ ] **ZIP パッケージ配布確認**: `reinstall.bat` 実行で生成される `dist/geol_route_mapper.zip` を QGIS の「ZIPからインストール」で読み込み動作することを確認する。
