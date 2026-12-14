# 语雀知识库离线阅读器导出工具

本目录包含可复用的语雀（Yuque）公开知识库导出脚本 `yuque_exporter.py`，可将任意公开语雀知识库（或指定分组）一键导出为支持离线浏览的多文档 HTML 阅读器。

## 使用方法

```bash
# 导出整个知识库
python yuque_exporter.py "https://www.yuque.com/<user>/<book>/<doc>" --out "./output"

# 仅导出指定目录分组（例如：Python进阶、Python基础、提示词工程）
python yuque_exporter.py "https://www.yuque.com/<user>/<book>/<doc>" --group "Python进阶" --out "./Python进阶_离线阅读器"
```

## 输出目录结构

- `index.html`：离线阅读器主入口（无外部依赖，支持 `file://` 直接双击打开）
- `data/docs.js`：全部文档正文、目录大纲与元数据
- `assets/images/`：本地化下载的所有文档配图

## 阅读器功能特性

- **双栏导航**：支持「知识库目录」切换文档与「本文大纲」滚动定位
- **主题与排版**：浅色 / 护眼 / 深色三套主题切换、字号调整（`A-` / `A+`）、阅读进度条
- **代码与图片**：语法高亮 + 一键复制代码、图片点击全屏放大、打印/导出 PDF
