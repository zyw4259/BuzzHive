"""项目文档只发往固定主机，某个仓库失败不影响同一期的其他项目。"""

import httpx

from buzzhive.editorial.adapters.github_readmes import GitHubReadmes


async def test_readmes_are_bounded_and_skip_code_failed_requests_and_untrusted_paths() -> None:
    paths: list[str] = []

    async def send(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.github.com"
        assert "authorization" not in request.headers
        paths.append(request.url.path)
        if "slow" in request.url.path:
            raise httpx.ReadTimeout("no reply")
        if "moved" in request.url.path:
            return httpx.Response(302, headers={"Location": "https://other.test/"})
        if "limited" in request.url.path:
            return httpx.Response(403)
        return httpx.Response(
            200,
            text=(
                "<script>bad code</script><pre>shell command</pre>"
                "<p>Draw maps from <b>CSV</b> tables.</p>"
                "<ul><li>Choose a projection.</li></ul>"
                + "".join(f"<p>{i}. {'long text ' * 50}</p>" for i in range(10))
            ),
        )

    reader = GitHubReadmes("BuzzHive", transport=httpx.MockTransport(send))
    found = await reader.excerpts(
        ["a/map", "a/map", "a/slow", "a/moved", "a/limited", "a/..", "a/x?url=", "a/b/c"]
    )
    assert list(found) == ["a/map"]
    assert len(paths) == 4
    assert found["a/map"].startswith("Draw maps from CSV tables.\nChoose a projection.")
    assert len(found["a/map"]) <= 1600
    assert "command" not in found["a/map"]
