# QQ Music Downloader 产品网站

独立的 Vite 静态站点。官网使用中文正文、海报式英文标题和实际软件截图。站点构建只需要 Node.js，浏览和部署不需要 Python、登录凭据、数据库或 API 密钥。

## 本地开发

使用 Node.js 24 LTS。在仓库根目录执行：

```powershell
cd website
npm ci
npm run dev
```

打开终端给出的本地地址，路径为 `/qqmusic-downloader/`。

```powershell
npm run build
npm run preview
```

生产文件输出到 `website/dist/`。用 Vite 的预览服务检查子路径和静态资源。站点的生产路径设于 `vite.config.js`，页面资源以 Vite 的 base 路径解析。

## GitHub Pages

1. 在目标仓库进入 **Settings → Pages → Build and deployment → Source**，选择 **GitHub Actions**。此设置需要仓库管理员权限。
2. 将官网和 `.github/workflows/website.yml` 合入 `main`。修改官网文件的推送会触发构建，也可以在 **Actions → QQ Music Downloader website → Run workflow** 选择 `main` 手动运行。
3. 工作流使用 Node.js 24 和 `npm ci` 构建，将 `website/dist/` 上传为 Pages artifact。只有 `main` 可以执行 Deploy，部署权限只分配给 Deploy 作业。
4. 等待 Deploy 成功，打开工作流提供的环境 URL，并检查首页、`#queue` 与分享图 `art/share.jpg`。

预期公开地址为 [stelliakkk.github.io/qqmusic-downloader](https://stelliakkk.github.io/qqmusic-downloader/)。迁移仓库时，同步更新 Vite base、`index.html` 的 canonical 和 Open Graph URL，以及 `robots.txt` 与 `sitemap.xml`。桌面程序的 PyInstaller 构建与便携包操作仍按仓库根目录说明执行。

## 内容与素材维护

| 文件或目录 | 内容与来源 |
| --- | --- |
| `index.html`、`src/` | 六个章节、响应式排版、截图切换与放大。应用版本变更时，先核对公开 Release 与 `src/qq_downloader/__init__.py`，再更新页面和截图。 |
| `public/art/studio*.webp`、`closing.webp` | 为网站生成的原创摄影风格图。首屏提供桌面两种分辨率和独立手机裁切。 |
| `public/art/{ember,still,fold,signal,grain}.webp` | 五张原创概念封面。作品名只用于标记视觉作品，无对应的可下载专辑。 |
| `public/art/share.jpg`、`public/favicon.svg` | 原创品牌分享图（1200 × 630，JPEG 用于分享平台兼容性）及唱片图标。 |
| `public/interface/` | v2.1.1 实际 Qt 界面的 WebP 截图。曲目、路径和任务状态来自离线示例；歌单和偏好图将程序自身的对话框截图叠到主窗口上。 |
| `public/fonts/` | Instrument Serif 的 Latin WOFF2（常规、斜体），由 Google Fonts 分发，本地托管并附 SIL OFL 1.1。中文使用系统字体。 |

仓库原有的 `docs/interface.png` 显示 v2.0.0。需要更新官网截图时，在 Windows 上安装桌面项目依赖，再从仓库根目录运行 `.\.venv\Scripts\python.exe -X utf8 website/tools/capture.py`。脚本使用系统微软雅黑、临时存储和离线示例，无需连接 QQ 音乐或扫码。

以 [v2.1.1 发布说明](https://github.com/stelliakkk/qqmusic-downloader/releases/tag/v2.1.1)、`CHANGELOG.md` 以及 `src/qq_downloader/` 的实现为产品文案依据。桌面应用及其第三方组件许可详见根目录的 `LICENSE` 和 `THIRD_PARTY.md`。展示字体的许可随字体文件提供。项目摄影和概念封面中未使用商业专辑封面、艺人照片或 QQ 音乐官方标识。
