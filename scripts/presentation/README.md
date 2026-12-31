# 对外汇报材料生成（仅演示用，非项目运行依赖）

这个目录里的脚本用来生成**项目汇报 PPT**，与 SalesPilot 本身的运行无关，项目运行与部署都不需要它们：

| 文件 | 作用 |
| --- | --- |
| `make_ppt.js` | 用 `pptxgenjs` 生成汇报 PPT |
| `pptx_layout_check.py` | PPT 版面体检：检查形状越界 + 文本框容量是否够 |

```bash
# 需要额外装一个仅用于汇报的依赖（不写进 requirements.txt）
npm install --no-save pptxgenjs
NODE_PATH=./node_modules node scripts/presentation/make_ppt.js 输出路径.pptx
./.venv/bin/python scripts/presentation/pptx_layout_check.py 输出路径.pptx
```

之所以单独隔离在 `scripts/presentation/` 而不是和 `scripts/` 里的建索引、检索基准脚本混在一起：后两者是项目本体的一部分（会被 CI 或运维流程调用），这两个只是对外演示的辅助工具，混在一起容易让人误以为项目依赖 npm 构建。
