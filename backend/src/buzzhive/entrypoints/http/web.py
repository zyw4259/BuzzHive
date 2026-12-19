"""前端构建产物和浏览器端路由的回退规则。"""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse


def serve_web(app: FastAPI, site: Path) -> None:
    """把前端构建产物挂在根路径下。

    前端是单页应用，/feeds/weibo-hot 这样的地址由浏览器端路由处理，
    所以找不到对应文件的「页面地址」都返回 index.html。
    看起来是在要文件的地址（带扩展名）找不到就是 404：
    否则浏览器要一个已经不存在的脚本，却拿回一张网页，报出来的错误很难看懂。
    """
    index = site / "index.html"

    @app.get("/{path:path}", include_in_schema=False)
    async def web(path: str) -> FileResponse:
        if path.startswith("api/"):
            raise HTTPException(status_code=404, detail="没有这个接口")
        target = (site / path).resolve()
        if path and target.is_file() and target.is_relative_to(site):
            # 带内容哈希的静态资源可以长期缓存
            hashed = target.relative_to(site).parts[0] == "assets"
            cache = "public, max-age=31536000, immutable" if hashed else "no-cache"
            return FileResponse(target, headers={"Cache-Control": cache})
        if "." in path.rsplit("/", 1)[-1]:
            raise HTTPException(status_code=404, detail="没有这个文件")
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
