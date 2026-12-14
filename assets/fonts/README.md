# 可选中文字体

PDF 导出必须使用支持中文的字体。程序按以下顺序查找：

1. `assets/fonts/NotoSansSC-Regular.otf`
2. `assets/fonts/NotoSansCJKsc-Regular.otf`
3. 系统字体（Windows 微软雅黑/黑体/宋体，macOS 苹方/黑体，Linux Noto CJK/文泉驿）

如果系统已有中文字体，无需在此放置文件。若没有，请自行下载
[Noto Sans SC](https://github.com/notofonts/noto-cjk)（SIL Open Font License），
命名为 `NotoSansSC-Regular.otf` 放入本目录。字体文件较大，`.gitignore` 已忽略
`assets/fonts/*.otf|*.ttf|*.ttc`，默认不纳入版本库；如需分发，请同时附上其 LICENSE。

没有可用字体时，导出会跳过 PDF、只生成 TXT，并在界面提示原因。