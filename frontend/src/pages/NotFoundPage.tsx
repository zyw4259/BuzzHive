import { Link } from "@tanstack/react-router";

import { Notice } from "@/ui/Notice";

export function NotFoundPage() {
  return (
    <div className="page">
      <Notice
        title="没有这个页面"
        action={
          <Link to="/" style={{ fontWeight: 550, textDecoration: "underline", textUnderlineOffset: 4 }}>
            回到热榜
          </Link>
        }
      >
        地址可能写错了，或者这个页面已经不在了。
      </Notice>
    </div>
  );
}
