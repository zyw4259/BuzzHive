// 开源报：头版的项目表是内文目录。数据和链接只取自入选仓库。
#let d = json(bytes(sys.inputs.report))
#let ink = rgb("#1b1b19")
#let red = rgb("#b8331c")
#let gray = rgb("#545550")
#let hair = rgb("#c7c5bc")
#let paper = rgb("#fcfbf6")
#let latin(..names) = names.pos().map(n => (name: n, covers: "latin-in-cjk"))
#let song = (..latin("Baskerville", "Times New Roman", "Libertinus Serif"), "Songti SC", "Source Han Serif SC", "Noto Serif CJK SC", "SimSun", "Noto Sans CJK SC", "PingFang SC")
#let hei = (..latin("Helvetica Neue", "Liberation Sans"), "PingFang SC", "Heiti SC", "Source Han Sans SC", "Noto Sans CJK SC", "Microsoft YaHei", ..song)
#let ui(body, size: 8pt, color: gray, bold: false) = text(font: hei, size: size, fill: color, weight: if bold { "bold" } else { "regular" }, body)
#let title(body, size: 16pt) = text(size: size, weight: "bold", body)
#let rule(w: 0.5pt, color: ink) = block(width: 100%, spacing: 0pt, line(length: 100%, stroke: w + color))
#let cap(body) = ui(body, size: 8.4pt, color: red, bold: true)
#let two(n) = if int(n) < 10 { "0" + str(n) } else { str(n) }
#let board = if d.kind == "daily" { "日榜" } else { "周榜" }
#let stamp = d.year + "年" + d.span
#let issue = if d.final { "定稿" } else { "截至 " + d.cutoff }
#let num(n) = if n == none { "—" } else if n < 1000 { str(n) } else {
  str(n).slice(0, -3) + "," + str(n).slice(-3)
}
#let external(item, body) = if item.url == "" { body } else { link(item.url, body) }
#let brief(s, limit) = if s.clusters().len() <= limit { s } else { s.clusters().slice(0, limit - 1).join() + "…" }
#let go(ref, body) = link(label("repo-" + ref), body)
#let copy(runs) = {
  let k = 0
  while k < runs.len() {
    let chars = runs.at(k).text.clusters()
    if runs.at(k).ref == "" { k += 1 }
    if k == runs.len() { chars.join(""); break }
    let last = if chars.len() > 0 { chars.pop() } else { "" }
    chars.join("")
    let marks = ()
    while k < runs.len() and runs.at(k).ref != "" {
      let r = runs.at(k)
      marks.push(go(r.ref, r.number))
      k += 1
    }
    box([#last#text(font: hei, size: 0.68em, baseline: -0.42em, fill: red, weight: "bold")[ #marks.join([, ])]])
  }
}
// 长仓库名只在目录中缩写，原名和链接保留在正文。
#let single(s, style) = layout(sz => {
  let n = s.clusters().len()
  while n > 2 and measure(style(brief(s, n))).width > sz.width { n -= 1 }
  style(brief(s, n))
})
#let n = d.materials.len()
#let peak = calc.max(1, ..d.materials.map(m => if m.stars == none { 0 } else { m.stars }))
#let mast = [#text(weight: "bold")[BuzzHive]#h(0.4em)#text(fill: red, "/ ")#d.title]
#set document(title: d.title + " · " + d.headline, author: d.brand, keywords: (d.period_key, "GitHub Trending"))
#set page(
  paper: "a4", fill: paper, margin: (x: 40pt, top: 37pt, bottom: 42pt),
  footer: context {
    rule(w: 0.55pt)
    v(7pt)
    grid(columns: (1fr, auto, 1fr), align: (left, center, right), ui(mast, color: ink),
      ui[#d.period_key  /  第#d.revision;版],
      ui(color: ink, bold: true)[#two(counter(page).get().first())  /  #two(counter(page).final().first())])
  },
)
#set text(font: song, size: 10pt, lang: "zh", region: "cn", fill: ink, top-edge: 0.8em, bottom-edge: -0.2em, hyphenate: false)
#set par(leading: 5pt, justify: false, spacing: 0pt)
#set block(spacing: 0pt)
#show link: it => it
#show heading: it => it.body

// 报头与封面文章
#grid(columns: (auto, 1fr, auto), align: (left + bottom, left + bottom, right + bottom),
  text(font: hei, size: 35pt, weight: "black")[BuzzHive],
  [#h(10pt)#text(size: 32pt, weight: "black")[开源报]],
  align(right)[#ui(size: 14pt, color: red, bold: true, d.title)#v(6pt)#ui(size: 7.5pt, bold: true)[OPEN SOURCE REVIEW]],
)
#v(10pt)
#rule(w: 2.3pt)
#v(6pt)
#grid(columns: (1fr, auto, 1fr), align: (left, center, right),
  ui(stamp, color: ink), ui(bold: true)[GITHUB TRENDING  /  #d.issue], ui(issue))
#v(6pt)
#rule()
#v(13pt)
#grid(columns: (1fr, 192pt), column-gutter: 16pt, align: left + horizon,
  {
    cap[头版  /  #if d.by_model [本期聚焦] else [规则简版]]
    v(10pt)
    block(context {
      set par(leading: 5pt)
      let width = measure(title(d.headline, size: 26pt)).width
      title(d.headline, size: if width > 590pt or (width > 305pt and width <= 375pt) { 21pt } else { 26pt })
    })
    v(11pt)
    block(text(size: 10.6pt, copy(d.lead)))
    if not d.by_model { v(6pt); ui([#brief(d.reason, 80)。保留项目原文。]) }
  },
  image("press.webp", width: 100%),
)
#v(13pt)
#if d.highlights.len() > 0 {
  rule()
  v(10pt)
  grid(columns: (1fr,) * d.highlights.len(), column-gutter: 21pt,
    ..d.highlights.enumerate().map(((i, runs)) => {
      set par(leading: 4.7pt)
      cap(if i == 0 { "怎么选" } else { "读榜笔记" })
      h(0.65em)
      text(size: 9.5pt, copy(runs))
    }),
  )
  v(12pt)
}
#rule(w: 1.6pt)
#v(10pt)
#grid(columns: (1fr, auto), align: left + bottom,
  [#title[项目速览]#h(8pt)#ui(size: 11pt, bold: true, color: red)[TOP #n]],
  ui[本期 #d.stats.stories 个仓库上榜　/　按位次与在榜时长综合排序],
)
#v(8pt)
#let row(..cells) = grid(columns: (22pt, 1fr, 1.28fr, 59pt, 43pt, 90pt), column-gutter: (4pt, 4pt, 4pt, 4pt, 13pt),
  align: (left + horizon, left + horizon, left + horizon, left + horizon, right + horizon, right + horizon), ..cells)
#rule()
#v(6pt)
#row(ui[序], ui[仓库], ui[用途], ui[主要语言], ui[最高名次], ui[新增 Star 峰值])
#v(6pt)
#for (i, item) in d.materials.enumerate() {
  let section = d.sections.at(i)
  let color = if i < 3 { red } else { ink }
  let topic = if section.kicker != "" { section.kicker } else { section.paragraphs.first().first().text.replace("仓库简介原文：", "") }
  rule(color: hair)
  block(width: 100%, height: 32pt, align(horizon, row(
    ui(two(item.number), bold: true, color: color, size: 9.3pt),
    single(item.title.split("/").last(), s => go(item.ref, ui(s, size: 9.2pt, color: ink, bold: true))),
    single(brief(topic, 44), s => go(item.ref, text(size: 9.5pt, s))),
    single(item.language, s => ui(s, size: 8.2pt)),
    ui(if item.rank == none { "—" } else { str(item.rank) }, size: 8.6pt),
    grid(columns: (1fr, 38pt), align: (left + horizon, right + horizon),
      if item.stars != none { box(width: 100% * item.stars / peak, height: 4pt, fill: if item.stars == peak { red } else { ink }) },
      ui(num(item.stars), bold: true, color: ink, size: 8.6pt)),
  )))
}
#rule()
#v(8pt)
#ui[数据取自 GitHub Trending #board;。最高名次与新增 Star 分别取档期内快照的最佳名次和最高读数，后者不作累加。]
#v(1fr)
#ui(size: 7.5pt)[#d.writer　/　项目说明依据榜单简介#if d.materials.any(m => m.readme) [及出刊时的公开 README 摘录]。#if d.notes.len() > 0 [　#brief(d.notes.first(), 62)]]

// 内页。一版五篇：通栏重点一篇，随后按行阅读双栏。单个项目不拆页。
#let article(i, feature: false, level: 0) = {
  let item = d.materials.at(i)
  let s = d.sections.at(i)
  let dense = level == 2
  let size = (10.6pt, 10pt, 9pt).at(level)
  set par(leading: (6.2pt, 5.4pt, 3.6pt).at(level))
  let metric = {
    if item.language != "" [#item.language　/　]
    if item.rank != none [#board;最高第#item.rank;名]
    if item.stars != none [　/　新增 Star 峰值 #num(item.stars)]
  }
  let text-of(p) = {
    let tag = if p.first().text.starts-with("场景：") { "场景" } else if p.first().text.starts-with("留意：") { "留意" } else { "" }
    if tag != "" {
      cap(tag)
      h(0.55em)
    }
    // 编号即本篇的序号；仓库名和文末标记直达原站。
    for run in p {
      if run.ref == "" { text(size: size, if tag != "" { run.text.trim(tag + "：", at: start) } else { run.text }) }
    }
  }
  block(width: 100%, breakable: false, {
    grid(columns: (auto, 1fr), column-gutter: 9pt, align: left + horizon,
      text(size: if feature { 26pt } else { 20pt }, weight: "bold", fill: red, two(item.number)),
      {
        [#heading(level: 1, external(item, ui(item.title, bold: true, color: ink, size: if feature { 11pt } else { 9.2pt })))#label("repo-" + item.ref)]
        v(4pt)
        ui(metric, size: 7.5pt)
      })
    if s.kicker != "" {
      v(if dense { 7pt } else { 10pt })
      block(title(s.kicker, size: if feature { 19pt } else if dense { 12pt } else { 14pt }))
    }
    v(if dense { 6pt } else { 9pt })
    if feature and s.paragraphs.len() > 1 {
      grid(columns: (1fr, 1fr), column-gutter: 24pt, text-of(s.paragraphs.first()), {
        for (k, p) in s.paragraphs.slice(1).enumerate() {
          if k > 0 { v(7pt) }
          block(text-of(p))
        }
      })
    } else {
      for (k, p) in s.paragraphs.enumerate() {
        if k > 0 { v(if dense { 5pt } else { 7pt }) }
        block(text-of(p))
      }
    }
    v(8pt)
    ui(size: 7.2pt)[#if item.duration != "" [#item.duration　·　]#external(item, [仓库 ↗])#if item.readme and item.url != "" [　#link(item.url + "#readme")[README ↗]]]
  })
}
#for start-index in range(0, n, step: 5) {
  pagebreak()
  let end-index = calc.min(n, start-index + 5)
  grid(columns: (1fr, auto), align: left + bottom,
    [#title(size: 19pt)[项目拆解]#h(9pt)#cap[ #two(start-index + 1) / #two(end-index)]],
    ui[#d.title　·　#stamp])
  v(9pt)
  rule(w: 1.6pt)
  let page(level) = {
    let gap = (18pt, 14pt, 9pt).at(level)
    v(gap)
    article(start-index, feature: true, level: level)
    for i in range(start-index + 1, end-index, step: 2) {
      v(gap)
      rule()
      v(gap)
      if i + 1 < end-index {
        grid(columns: (1fr, 1fr), grid.vline(x: 1, stroke: 0.5pt + hair),
          pad(right: 12pt, article(i, level: level)), pad(left: 12pt, article(i + 1, level: level)))
      } else { article(i, feature: true, level: level) }
    }
  }
  layout(sz => {
    let level = 0
    while level < 2 and measure(block(width: sz.width, page(level))).height > 720pt { level += 1 }
    page(level)
  })
}
