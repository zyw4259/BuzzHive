// BuzzHive 解读报告的版面。
//
// 数据由 sys.inputs.report 传入（JSON，见 editorial/domain/report.py 的 ReportDocument）。
// 这里只管排版：外来的文字一律当作字符串放进版面，不当作标记解析。
//
// 版式参照报纸的头版：全篇只用一套栏。左边一条固定宽度的侧栏，右边主栏，两栏之间一条
// 从版心顶部画到底部的细线。侧栏放导读（要点、目录）和每篇用到的素材；主栏里一个标题
// 领一篇正文，正文排成等高的两栏。每个版块都对齐这两条边，所以页面是齐的。
// 一篇在页底放不下时只在段落之间拆开，后半截到下一页，侧栏注明「接上页」。
// 纸是很浅的冷灰，字和线只有墨色与两档灰，没有别的颜色。

#let data = json(bytes(sys.inputs.report))

// ---------------------------------------------------------------- 颜色与字体

#let paper = rgb("#f2f3f5")
#let ink = rgb("#161616")
#let soft = rgb("#3b3b3b")
#let grey = rgb("#6f7276")
#let faint = rgb("#a2a5a9")
#let hairline = paper.darken(19%)

// 字体按顺序取第一个装了的：前面是 macOS 自带的，后面是 Linux、Windows 上常见的。
// 西文与数字单独指定，不用中文字体里的拉丁字母；Libertinus Serif 随排版引擎自带，总是有的。
#let emoji = ("Apple Color Emoji", "Noto Color Emoji", "Segoe UI Emoji")
#let cjk-serif = ("Songti SC", "Source Han Serif SC", "Noto Serif CJK SC", "STSong", "SimSun")
#let cjk-sans = ("PingFang SC", "Hiragino Sans GB", "Source Han Sans SC", "Noto Sans CJK SC", "Microsoft YaHei", "WenQuanYi Micro Hei")
#let latin(..names) = names.pos().map(name => (name: name, covers: "latin-in-cjk"))
// 正文：宋体配 Times 一路的西文
#let song = (..latin("STIX Two Text", "Times New Roman", "Liberation Serif", "Libertinus Serif"), ..cjk-serif, ..cjk-sans, ..emoji)
// 标题：宋体的粗体只是中等偏粗，西文配 Baskerville 的半粗体才不会比汉字重
#let display = (..latin("Baskerville", "Times New Roman", "Liberation Serif", "Libertinus Serif"), ..cjk-serif, ..cjk-sans, ..emoji)
// 小字说明：黑体
#let hei = (..latin("Helvetica Neue", "Arial", "Liberation Sans"), ..cjk-sans, ..emoji)

// 字的上下沿定死，一行的高度就只由字号和行距决定，不随这一行里有没有西文、上标而变
#let serif(size: 9pt, fill: ink, weight: "regular", tracking: 0pt, body) = text(font: song, size: size, fill: fill, weight: weight, tracking: tracking, top-edge: 0.8em, bottom-edge: -0.2em, body)
#let sans(size: 6.8pt, fill: grey, weight: "regular", tracking: 0.04em, body) = text(font: hei, size: size, fill: fill, weight: weight, tracking: tracking, top-edge: 0.8em, bottom-edge: -0.2em, body)

// ---------------------------------------------------------------- 尺寸

#let margin-x = 19mm
#let margin-top = 21mm
#let margin-bottom = 20mm
#let side = 112pt // 侧栏的宽度
#let gap = 30pt // 侧栏与主栏之间，中间是那条细线
#let gutter = 24pt // 主栏两栏之间
#let size = 9.8pt // 正文字号
#let pitch = 17.4pt // 正文一行占的高度
#let pad-top = 17pt // 每个版块上下的留白，全篇用同一个数
#let pad-bottom = 22pt

// ---------------------------------------------------------------- 小工具

// 千分位：1278 → 1,278
#let num(n) = {
  let s = str(n)
  let k = s.len()
  let out = ""
  for (i, c) in s.clusters().enumerate() {
    if i > 0 and calc.rem(k - i, 3) == 0 { out += "," }
    out += c
  }
  out
}

// 日期与时刻：汉字和数字之间不留空（「12月12日」，不是「12 月 12 日」）。
// 这个开关按段落生效，所以把日期放进一个小盒子里单独排。
#let date(s) = box(text(cjk-latin-spacing: none, s))

// 外链：有地址才做成链接
#let outlink(url, body) = if url == "" { body } else { link(url, body) }

#let materials = (:)
#for item in data.materials { materials.insert(item.ref, item) }
// 跳到文末索引里的那件素材；素材不在清单里就不做链接
#let jump(ref, body) = if ref in materials { link(label("m-" + ref), body) } else { body }

#let rule(w: 0.5pt, c: ink) = block(above: 0pt, below: 0pt, line(length: 100%, stroke: w + c))

// ---------------------------------------------------------------- 带编号的正文

// 编号画成上标的小数字，像脚注号；几个连着时用逗号隔开。点一下跳到文末的那件素材。
#let marks(chips) = {
  let small(body) = text(font: song, size: 0.6em, baseline: -0.5em, fill: grey, weight: "regular", body)
  h(0.06em)
  for (k, item) in chips.enumerate() {
    if k > 0 { small(",") }
    jump(item.ref, small(item.number))
  }
}

// 不能出现在行首的标点
#let closing = regex("^[。，、；：！？）」』”’》…—.,;:!?)]+")
#let han-char = regex("^\p{Han}$")
#let latin-char = regex("^[0-9A-Za-z]$")

// 一段带编号的文字。
// 编号和它前后的字粘成一组不拆行：编号前面的那个字、连着的几个编号、紧跟着的句读。
// 否则一行可能以孤零零的编号开头，或者以句号开头。
#let prose(runs) = {
  let n = runs.len()
  let i = 0
  let taken = 0 // 下一段文字开头已经被前面那一组带走了几个字节
  while i < n {
    let words = ""
    if runs.at(i).ref == "" {
      words = runs.at(i).text.slice(taken)
      i += 1
    }
    taken = 0
    if i >= n or runs.at(i).ref == "" {
      words // 后面不是编号：照常排
    } else {
      // 把前面文字的最后一个字（按字素，免得拆开一个表情或生僻字）留给这一组
      let parts = words.clusters()
      let last = if parts.len() > 0 { parts.pop() } else { "" }
      if last.trim() == "" {
        words
        last = ""
      } else if parts.len() > 0 {
        parts.join("")
        // 汉字与西文、数字之间那一点自动的空隙不会越过这一组的边界（「第 1名」），这里补上
        let before = parts.last()
        let split = (
          (before.match(latin-char) != none and last.match(han-char) != none)
            or (before.match(han-char) != none and last.match(latin-char) != none)
        )
        if split { h(0.25em, weak: true) }
      }
      let chips = ()
      while i < n and runs.at(i).ref != "" {
        chips.push(runs.at(i))
        i += 1
      }
      let tail = ""
      if i < n {
        let found = runs.at(i).text.match(closing)
        if found != none { tail = found.text }
      }
      taken = tail.len()
      box({
        last
        marks(chips)
        tail
      })
    }
  }
}

// ---------------------------------------------------------------- 等高的两栏

// 正文的排法：每行一样高，段间距等于行距，段首缩进两个字。
// 不做孤行寡行的回避：报纸的栏本来就这样断，而且那样每行的高度就不再相等。
#let body-text(paragraphs) = {
  set text(font: song, size: size, fill: ink, top-edge: 0.8em, bottom-edge: -0.2em, costs: (widow: 0%, orphan: 0%))
  set par(justify: true, leading: pitch - size, spacing: pitch - size, first-line-indent: (amount: 2em, all: true))
  for paragraph in paragraphs { par(prose(paragraph)) }
}

// 一截正文排在 width 这么宽的一栏里有几行。每一行占的高度都是 pitch，量出总高度就知道了。
#let line-count(paragraphs, width) = calc.max(
  1,
  calc.round((measure(block(width: width, body-text(paragraphs))).height + pitch - size) / pitch),
)

// 把一截正文排成两栏，两栏一样高，整块不跨页。width 是主栏的宽度。
// 块的高度定成正好「总行数的一半」那么多行：第一栏排满，其余的到第二栏。
#let two-columns(paragraphs, width) = {
  let per = calc.ceil(line-count(paragraphs, (width - gutter) / 2) / 2)
  block(width: 100%, height: per * pitch - (pitch - size) + 0.2pt, above: 0pt, below: 0pt, breakable: false, columns(2, gutter: gutter, body-text(paragraphs)))
}

// 同上，但允许跨页，在哪一行断由排版引擎决定。只用在没法在段落之间拆开的正文上
// （一段就比一页还长）。高度里多留不到一行的余量：跨页时两页各取整行，余量保证后一栏
// 不会溢出到版块外面。
#let two-columns-flowing(paragraphs, width) = {
  let per = calc.ceil(line-count(paragraphs, (width - gutter) / 2) / 2)
  block(width: 100%, height: per * pitch - (pitch - size) + pitch - 0.6pt, above: 0pt, below: 0pt, breakable: true, columns(2, gutter: gutter, body-text(paragraphs)))
}

// 后面先占住一段高度：页底剩下的地方不够放「这一块加后面这么高」时，整块挪到下一页
#let keep-with-next(reserve, body) = {
  block(breakable: false, above: 0pt, below: 0pt, width: 100%, { body; v(reserve) })
  v(-reserve)
}

// ---------------------------------------------------------------- 标题

// 在最靠近中间的句读处把标题分成两行（句读本身略去，冒号留着）
#let split-head(s) = {
  let cs = s.clusters()
  let n = cs.len()
  let best = none
  for (i, c) in cs.enumerate() {
    if c in ("，", "；", "：", " ", "　", ",", "、") and i > 2 and i < n - 3 {
      if best == none or calc.abs(i - n / 2) < calc.abs(best - n / 2) { best = i }
    }
  }
  if best == none { return (s,) }
  let keep = cs.at(best) == "："
  (cs.slice(0, if keep { best + 1 } else { best }).join(""), cs.slice(best + 1).join(""))
}

// 头条：一行放得下就一行（可以略缩一点）；放不下就在句读处分成两行；再不行才自然折行。
// 汉字的标题不能让排版引擎随便找个地方折，那样会把一个词拆在两行。
#let headline(s, at: 28pt, shrink: 0.84) = layout(sz => {
  let style(size, body) = text(font: display, size: size, weight: "semibold", fill: ink, tracking: -0.015em, top-edge: 0.86em, bottom-edge: -0.14em, body)
  let one = measure(style(at, s)).width
  let lines = split-head(s)
  set par(justify: false, leading: 0.34em, spacing: 0.34em, first-line-indent: 0pt)
  if one <= sz.width {
    style(at, s)
  } else if one * shrink <= sz.width {
    style(at * (sz.width / one) * 0.995, s)
  } else if lines.len() == 2 {
    let widest = calc.max(..lines.map(l => measure(style(at, l)).width))
    let size = if widest <= sz.width { at } else { at * (sz.width / widest) * 0.995 }
    stack(dir: ttb, spacing: size * 0.36, ..lines.map(l => style(size, l)))
  } else {
    style(at * shrink, s)
  }
})

// 截短到 n 个字
#let clip(s, n) = {
  let cs = s.clusters()
  if cs.len() <= n { s } else { cs.slice(0, calc.max(1, n - 1)).join("") + "…" }
}

// 一行放得下的最长的一段：放不下就从末尾截短
#let fit-line(s, width, style) = {
  let n = s.clusters().len()
  while n > 4 and measure(style(clip(s, n))).width > width { n -= 1 }
  style(clip(s, n))
}

// ---------------------------------------------------------------- 页面

#let status = if data.final { "定稿" } else { "未定稿" }
#let stamp = data.brand + " · " + data.title + " · " + data.period_key + " · 第" + str(data.revision) + "版"
// 内页页眉上的档期：2026年第50周；2026年12月12日 星期六
#let folio = data.year + "年" + if data.issue_label != "" { data.issue_label } else { data.span }

#set document(
  title: data.title + " · " + data.span,
  author: data.brand,
  keywords: (data.brand, data.title, data.period_key),
)

#set page(
  paper: "a4",
  fill: paper,
  margin: (top: margin-top, bottom: margin-bottom, x: margin-x),
  // 侧栏与主栏之间的细线，每一页都从版心的顶画到底；第一页从报名下面开始
  background: context {
    let starts = query(<body-start>)
    let begin = if counter(page).get().first() == 1 and starts.len() > 0 {
      starts.first().location().position().y
    } else {
      margin-top
    }
    place(top + left, dx: margin-x + side + gap / 2, dy: begin, line(angle: 90deg, length: 297mm - begin - margin-bottom, stroke: 0.5pt + hairline))
  },
  header: context {
    if counter(page).get().first() > 1 {
      grid(
        columns: (side + gap, 1fr, auto),
        align: (left + bottom, left + bottom, right + bottom),
        serif(size: 9.6pt, weight: "bold", tracking: 0.24em, data.title),
        sans(date(folio)),
        sans(size: 7.4pt, fill: ink)[#counter(page).display()],
      )
      v(-6pt)
      line(length: 100%, stroke: 0.8pt + ink)
    }
  },
  footer: sans(size: 6.2pt, fill: faint, stamp),
)

#set text(font: song, size: size, fill: ink, lang: "zh", region: "cn")
#set par(justify: true)
#show link: it => it

// 每篇的标题是一个 heading，所以会进 PDF 的书签
#show heading: set block(above: 0pt, below: 0pt)
#show heading.where(level: 1): it => text(font: display, size: 18pt, weight: "semibold", fill: ink, tracking: -0.01em, top-edge: 0.86em, bottom-edge: -0.14em, it.body)

// 一行两格：侧栏、主栏
#let row(aside, main) = grid(
  columns: (side, 1fr),
  column-gutter: gap,
  align: (left + top, left + top),
  pad(top: pad-top, bottom: pad-bottom, aside),
  pad(top: pad-top, bottom: pad-bottom, main),
)

// 侧栏里的小栏名
#let side-label(body) = block(above: 0pt, below: 0pt, serif(size: 9.6pt, weight: "bold", tracking: 0.24em, body))

// 侧栏里的说明文字
#let side-note(body) = {
  set par(justify: false, leading: 5pt, first-line-indent: 0pt)
  sans(tracking: 0.02em, body)
}

// 侧栏里的一条：上面一条细线，前面一个小记号，后面是文字，可以再带一行小字
#let side-item(marker, body, meta: none, first: false) = block(breakable: false, above: 0pt, below: 0pt, width: 100%, {
  if not first { rule(c: hairline) }
  v(7pt)
  grid(
    columns: (14pt, 1fr),
    sans(tracking: 0pt, marker),
    {
      set par(justify: false, leading: 5pt, spacing: 5pt, first-line-indent: 0pt)
      body
      if meta != none {
        linebreak()
        sans(size: 6.6pt, fill: faint, tracking: 0pt, meta)
      }
    },
  )
  v(8pt)
})

// 一篇的标题与点题。同时留一个记号，目录靠它知道这一篇在第几页。
#let article-head(section) = {
  place([#metadata(section.title)<article>])
  heading(level: 1, section.title)
  if section.kicker != "" {
    v(9pt)
    block(above: 0pt, below: 0pt, serif(size: 10.4pt, fill: grey, section.kicker))
  }
  v(15pt)
}

// ---------------------------------------------------------------- 报名

#let nameplate = block(width: 100%, above: 0pt, below: 0pt, breakable: false, {
  align(center, {
    set par(leading: 0pt, spacing: 0pt, justify: false)
    text(font: song, size: 7.4pt, tracking: 0.46em, fill: soft, top-edge: 0.8em, bottom-edge: -0.2em)[#h(0.46em)#upper(data.brand)]
    v(9pt)
    text(font: song, size: 33pt, weight: "bold", tracking: 0.36em, fill: ink, top-edge: 0.86em, bottom-edge: -0.12em)[#h(0.36em)#data.title]
  })
  v(11pt)
  rule(w: 0.8pt)
  v(5.5pt)
  grid(
    columns: (1fr, auto, 1fr),
    align: (left, center, right),
    sans(fill: soft, date(data.year + "年" + data.span)),
    sans(fill: soft)[#if data.issue_label != "" [#date(data.issue_label)#h(1.2em)]#date("第" + str(data.revision) + "版")#h(1.2em)#status],
    sans(fill: soft)[#if not data.final [素材截至#date(data.cutoff)] else [#date(data.published)发表]],
  )
  v(5.5pt)
  rule(w: 0.8pt)
})

#nameplate
#block(above: 0pt, below: 0pt, [#metadata(none)<body-start>])

// ---------------------------------------------------------------- 第一行：侧栏是导读，主栏是头条、导语和第一篇

// 侧栏：要点和目录
#let briefing = {
  if data.highlights.len() > 0 {
    side-label[要点]
    v(4pt)
    for (i, item) in data.highlights.enumerate() {
      side-item(str(i + 1), serif(size: 8.6pt, prose(item)), first: i == 0)
    }
    v(14pt)
  }
  if data.sections.len() > 0 {
    side-label[本期]
    v(4pt)
    for (i, section) in data.sections.enumerate() {
      block(breakable: false, above: 0pt, below: 0pt, width: 100%, {
        if i > 0 { rule(c: hairline) }
        v(7pt)
        grid(
          // 页码那一格的宽度定死：标题怎么折行就不随页码变
          columns: (1fr, 30pt),
          column-gutter: 6pt,
          align: (left + top, right + top),
          {
            set par(justify: false, leading: 5pt, first-line-indent: 0pt)
            serif(size: 8.6pt, section.title)
          },
          // 这一篇在第几页，要等版面排完才知道
          context {
            let marks = query(<article>)
            if marks.len() > i { sans(tracking: 0pt)[第 #counter(page).at(marks.at(i).location()).first() 页] }
          },
        )
        v(8pt)
      })
    }
  }
}

// 主栏最上面：头条、导语、署名
#let opening = {
  headline(data.headline)
  v(17pt)
  block(above: 0pt, below: 0pt, {
    set text(font: song, size: 11.6pt, fill: soft, top-edge: 0.8em, bottom-edge: -0.2em)
    set par(justify: true, leading: 9pt, first-line-indent: 0pt)
    prose(data.lead)
  })
  v(13pt)
  // 署名行：谁写的、依据什么
  block(above: 0pt, below: 0pt, sans[#text(fill: soft, weight: "medium", data.writer)#if data.by_model [ 撰写] else [ 生成]#h(1em)规则选稿与校对#h(1em)#data.stats.sources 个平台 #num(data.stats.stories) 件事里选出 #data.stats.selected 件])
  // 规则生成的简版：在正文前面说清楚
  if not data.by_model {
    v(12pt)
    block(width: 100%, above: 0pt, below: 0pt, stroke: (top: 0.5pt + ink, bottom: 0.5pt + ink), inset: (y: 8pt), {
      set par(justify: true, leading: 5.6pt, first-line-indent: 0pt)
      serif(size: 8.8pt)[#text(weight: "bold")[编者按]#h(0.8em)这是按规则生成的简版：只列出哪些事最热、各在哪些平台，没有归纳和分析。没有用上模型的原因：#data.reason。]
    })
  }
}

// ---------------------------------------------------------------- 各篇

// 侧栏里的素材清单
#let sources(shown, more) = {
  set text(cjk-latin-spacing: none)
  side-label[素材]
  v(4pt)
  for (k, item) in shown.enumerate() {
    side-item(
      jump(item.ref, item.number),
      outlink(item.url, serif(size: 8.2pt, item.title)),
      meta: item.standing,
      first: k == 0,
    )
  }
  if more > 0 {
    rule(c: hairline)
    v(7pt)
    sans(size: 6.6pt, fill: faint, tracking: 0pt)[另有#more;件，见文末索引]
  }
}

// 这一篇用到的素材，不超过 room 这么高（旁边主栏的高度）：放不下的不列，注明见索引
#let sources-within(section, room) = {
  let used = section.refs.filter(ref => ref in materials).map(ref => materials.at(ref))
  let shown = ()
  let taken = 24pt
  for item in used {
    let height = measure(block(width: side, sources((item,), 0))).height - 18pt
    if shown.len() > 0 and taken + height > room { break }
    shown.push(item)
    taken += height
  }
  if used.len() > 0 { sources(shown, used.len() - shown.len()) }
}

// 拆到下一页的那一截，侧栏里注明它接的是哪一篇
#let continued(section) = {
  side-label[接上页]
  v(11pt)
  block(above: 0pt, below: 0pt, {
    set par(justify: false, leading: 5pt, first-line-indent: 0pt)
    serif(size: 8.6pt, fill: grey, section.title)
  })
}

// 一篇里的一截，是版面上的一块。
//   front    头版的那一块：侧栏是导读，主栏先是头条和导语，下面才是这一篇
//   begins   这一截是一篇的开头：带标题，侧栏列素材；否则是接上页的一截
//   flowing  允许这一块跨页（见 two-columns-flowing）；平常一块不跨页
#let chunk(section, paragraphs, width, front: false, begins: true, flowing: false) = {
  let body = if section == none {
    []
  } else if flowing {
    two-columns-flowing(paragraphs, width)
  } else {
    two-columns(paragraphs, width)
  }
  let main = {
    if front {
      opening
      if section != none { v(pad-bottom); rule(); v(pad-top) }
    }
    if section != none and begins { article-head(section) }
    body
  }
  let aside = if front {
    briefing
  } else if begins {
    sources-within(section, measure(block(width: width, main)).height)
  } else {
    continued(section)
  }
  let top-rule = if begins and not front { rule() }
  if flowing {
    // 页底只够放一条线时，线跟着这一块到下一页去
    if top-rule != none { keep-with-next(pad-top + 80pt, top-rule) }
    row(aside, main)
  } else {
    block(breakable: false, above: 0pt, below: 0pt, width: 100%, { top-rule; row(aside, main) })
  }
}

// 分页。每一块都不跨页，放不下时排版引擎会把它整块挪到下一页；这里要决定的只是一篇
// 放不下时在哪儿把它拆开。做法是自己记着这一页已经用掉多高（cursor）：
//   整篇放得下，就整篇放；
//   放不下，从后往前找一个段落之间的断处，让前一截正好留在这一页，后一截到下一页，
//     两截都不能太短（前一截每栏至少 4 行，后一截至少 3 行）；
//   找不到这样的断处，整篇到下一页去；
//   已经在页首还是放不下（一段就比一页长），才交给引擎逐行去断，此后不再知道排到了哪儿。
// 所以正文只在段落之间断开，不会有一两行落单在下一页的顶上。
#layout(sz => {
  let width = sz.width - side - gap // 主栏的宽度
  let column = (width - gutter) / 2
  let usable = 297mm - margin-top - margin-bottom - 2pt // 留一点余量，量出来的高度和实际排出来的差不到这么多
  let tall(body) = measure(block(width: sz.width, body)).height
  let enough(paragraphs, least) = line-count(paragraphs, column) >= 2 * least - 1

  let cursor = tall(nameplate) // 这一页已经用掉的高度；none 表示不知道了
  if data.sections.len() == 0 { chunk(none, (), width, front: true) }
  for (i, section) in data.sections.enumerate() {
    let rest = section.paragraphs
    let begins = true
    while rest.len() > 0 {
      let front = i == 0 and begins
      let make(paragraphs, flowing: false) = chunk(section, paragraphs, width, front: front, begins: begins, flowing: flowing)
      if cursor == none {
        make(rest, flowing: true)
        rest = ()
      } else {
        let whole = make(rest)
        let height = tall(whole)
        if cursor + height <= usable {
          whole
          cursor += height
          rest = ()
        } else {
          let cut = 0
          let k = rest.len() - 1
          while k >= 1 and cut == 0 {
            if enough(rest.slice(0, k), 4) and enough(rest.slice(k), 3) and cursor + tall(make(rest.slice(0, k))) <= usable { cut = k }
            k -= 1
          }
          if cut > 0 {
            make(rest.slice(0, cut))
            rest = rest.slice(cut)
            begins = false
            cursor = 0pt // 后一截放不进这一页剩下的地方，会被挪到下一页的页首
          } else if cursor > 0pt and not front {
            cursor = 0pt // 整篇到下一页去，再试一次
          } else {
            make(rest, flowing: true)
            rest = ()
            cursor = none
          }
        }
      }
    }
  }
})

// ---------------------------------------------------------------- 接下来留意

#if data.watch.len() > 0 {
  block(breakable: false, above: 0pt, below: 0pt, width: 100%, {
    rule()
    row(
      side-label[接下来留意],
      {
        for (i, item) in data.watch.enumerate() {
          if i > 0 { v(9pt); rule(c: hairline); v(9pt) }
          block(above: 0pt, below: 0pt, {
            set par(justify: true, leading: 6.8pt, first-line-indent: 0pt)
            serif(size: 10pt, prose(item))
          })
        }
      },
    )
  })
}

// ---------------------------------------------------------------- 热度前十

// 一行：名次、标题、一条细柱、读数。标题太长就截短，点一下跳到索引。
#let hot-row(i, item) = block(height: 16pt, width: 100%, above: 0pt, below: 0pt, grid(
  columns: (13pt, 56%, 1fr),
  align: (left + horizon, left + horizon, left + horizon),
  sans(size: 6.4pt, tracking: 0pt, str(i + 1)),
  layout(sz => jump(item.ref, fit-line(item.title, sz.width - 8pt, t => serif(size: 9pt, t)))),
  layout(sz => {
    box(width: (sz.width - 22pt) * calc.max(item.heat, 1) / 100, height: 2pt, fill: ink)
    h(5pt)
    sans(fill: ink, weight: "medium", tracking: 0pt, str(item.heat))
  }),
))

#block(breakable: false, above: 0pt, below: 0pt, width: 100%, {
  rule()
  row(
    {
      side-label[热度前#if data.hottest.len() >= 10 [十] else [列]]
      v(10pt)
      side-note[统一读数，三个平台同时排第一记为 100。这一期共 #data.stats.sources 个平台、#num(data.stats.stories) 件事上榜，其中 #num(data.stats.multi_source) 件同时出现在不止一个平台。各#data.stats.bar_unit;新出现的事件数#if data.stats.peak != "" [，最多的是#date(data.stats.peak)的 #num(data.stats.peak_value) 件]。#if data.stats.carried > 0 [另有 #num(data.stats.carried) 件在#if data.kind == "daily" [这一天] else [这一周]开始时已经在榜上。]]
    },
    {
      for (i, ref) in data.hottest.enumerate() {
        if ref in materials { hot-row(i, materials.at(ref)) }
      }
    },
  )
})

// ---------------------------------------------------------------- 素材索引

// 一件素材一行：编号、标题、热度。正文用到的另起一行列出它在各平台上的位置，各自是链接；
// 没用到的颜色浅一档，只在标题后面带一句它最好的位置。
#let index-row(item) = block(breakable: false, above: 0pt, below: 0pt, width: 100%, inset: (y: if item.cited { 5pt } else { 3.6pt }), {
  let tone = if item.cited { ink } else { grey }
  grid(
    columns: (20pt, 1fr, 22pt),
    align: (left + top, left + top, right + top),
    [#sans(fill: tone, weight: if item.cited { "bold" } else { "regular" }, tracking: 0pt, item.number)#label("m-" + item.ref)],
    {
      set par(justify: false, leading: 4.4pt, spacing: 4.4pt, first-line-indent: 0pt)
      set text(cjk-latin-spacing: none)
      outlink(item.url, serif(size: 8.4pt, fill: tone, item.title))
      if item.cited {
        linebreak()
        sans(size: 6.6pt, fill: faint, tracking: 0pt, {
          for (k, place) in item.places.enumerate() {
            if k > 0 [#h(0.5em)·#h(0.5em)]
            outlink(place.url, place.where)
            if place.label != "" [（#place.label）]
          }
          if item.more > 0 [#h(0.5em)·#h(0.5em)另有#item.more;个平台]
          if item.duration != "" [#h(0.5em)·#h(0.5em)#item.duration]
        })
      } else {
        h(0.8em)
        sans(size: 6.6pt, fill: faint, tracking: 0pt, item.summary)
      }
    },
    serif(size: 8.4pt, fill: tone, str(item.heat)),
  )
})

#keep-with-next(pad-top + 28pt * 3, rule())
#row(
  {
    side-label[素材索引]
    v(10pt)
    side-note[这一期按规则选出的 #data.materials.len() 件事，越靠前越受关注。正文里的上标数字指向这里；标题与平台名点开是原文，右边是热度。颜色浅的是正文没有用到的。]
  },
  { for item in data.materials { index-row(item) } },
)

// ---------------------------------------------------------------- 这份报告是怎么来的

#block(breakable: false, above: 0pt, below: 0pt, width: 100%, {
  rule()
  row(
    side-label[这份报告是#linebreak()怎么来的],
    {
      let step(name, body) = block(above: 0pt, below: 0pt, {
        set par(justify: true, leading: 5.6pt, first-line-indent: 0pt)
        serif(size: 8.8pt, fill: soft)[#text(weight: "bold", fill: ink, name)#h(0.8em)#body]
      })
      step("规则选稿")[把这段时间各榜单上的条目聚成事件，按位次、出现的平台数和在榜时长排序，选出最受关注的几十件。同样的数据选两次，结果一样。]
      v(8pt)
      step(if data.by_model { "模型撰写" } else { "模板撰写" })[
        #if data.by_model [#data.writer 只拿到这些素材的标题、平台摘要和榜单数据，把它们归纳成几个话题写成文章。它没有读原文，可能有错。] else [这一版没有用上模型，按固定句式把素材列了出来。]
      ]
      v(8pt)
      step("规则校对")[逐句检查：编号指向的素材是否存在，每句话有没有依据，数字在素材里找不找得到。位次、热度和链接都取自入库的榜单数据，不取自模型。]
      v(11pt)
      block(above: 0pt, below: 0pt, {
        set par(justify: false, leading: 4.4pt, first-line-indent: 0pt)
        sans(size: 6.6pt, fill: faint)[
          #date(data.published)发表#if data.by_model and data.calls > 0 [ · 调用模型#data.calls;次 · 输入 #num(data.prompt_tokens) / 输出 #num(data.completion_tokens) token · #data.seconds 秒]#if not data.final [ · 这一期还没结束，素材截至#date(data.cutoff)]
        ]
      })
      if data.notes.len() > 0 {
        v(9pt)
        block(above: 0pt, below: 0pt, {
          set par(justify: false, leading: 5pt, first-line-indent: 0pt)
          serif(size: 8.4pt, fill: grey)[#text(weight: "bold", fill: ink)[校对提醒]#h(0.8em)#data.notes.join("；")]
        })
      }
    },
  )
})
