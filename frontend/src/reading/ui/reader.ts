import type { BookDetail, Page, Tool } from "../api/types.ts";
import { toolNames, tools } from "../api/types.ts";
import { action, el, icon, notice, picture, top } from "./dom.ts";

export interface ReaderView {
  book: BookDetail;
  page: Page;
  back: string;
  selected: Tool | null;
  value: string;
  saved: string;
  busy: boolean;
  playing: boolean;
  recording?: boolean;
  followAlong?: HTMLElement | null;
  message: string;
  pending: boolean;
  retryLabel: string;
  turn: (index: number) => void;
  toggle: (tool: Tool) => void;
  speak: () => void;
  input: (value: string) => void;
  save: () => void;
  retry: () => void;
}
export function reader(s: ReaderView): DocumentFragment {
  const frag = document.createDocumentFragment();
  frag.append(top(s.book.title, s.back));
  const image = s.book.assetRefs.find((a) => a.assetId === s.page.imageAssetId);
  if (image) frag.append(picture(image.url, `第 ${s.page.pageIndex + 1} 页插画`, "illustration"));
  const story = el("section", undefined, "story");
  const speak = action(
    s.playing ? "停止朗读" : "朗读本页",
    s.speak,
    "secondary listen",
    s.playing ? "stop" : "speaker-high",
  );
  speak.disabled = (s.busy || s.recording === true) && !s.playing;
  story.append(el("p", s.page.text), speak);
  frag.append(story);
  const pager = el("nav", undefined, "pager");
  pager.setAttribute("aria-label", "翻页");
  const previous = action("上一页", () => s.turn(s.page.pageIndex - 1), "secondary", "caret-left");
  const next = action("下一页", () => s.turn(s.page.pageIndex + 1), "primary", "caret-right");
  previous.dataset.focus = "previous";
  next.dataset.focus = "next";
  speak.dataset.focus = "listen";
  previous.disabled = s.busy || s.pending || s.page.pageIndex === 0;
  next.disabled = s.busy || s.pending || s.page.pageIndex + 1 >= s.book.pageCount;
  const counter = el("strong", `${s.page.pageIndex + 1} / ${s.book.pageCount}`);
  counter.setAttribute("aria-live", "polite");
  pager.append(previous, counter, next);
  frag.append(pager);
  const toolbar = el("div", undefined, "tools");
  toolbar.setAttribute("role", "group");
  toolbar.setAttribute("aria-label", "阅读工具");
  const glyphs = {
    readAlong: "microphone",
    question: "chat-circle-text",
    expression: "star",
    creation: "pencil-simple",
  };
  for (const t of tools) {
    const b = action(toolNames[t], () => s.toggle(t), "tool", glyphs[t]);
    b.disabled = s.busy;
    b.dataset.focus = "tool-" + t;
    b.setAttribute("aria-expanded", String(s.selected === t));
    if (s.selected === t) b.setAttribute("aria-controls", "reading-tool");
    toolbar.append(b);
  }
  frag.append(toolbar);
  if (s.selected) {
    const t = s.selected,
      section = el("section", undefined, "panel");
    section.id = "reading-tool";
    const bar = el("div", undefined, "list-title");
    const h = el("h2", toolNames[t]);
    bar.append(
      h,
      action("收起", () => s.toggle(t), "subtle", "caret-up"),
    );
    section.append(bar, el("p", s.page.prompts[t]));
    if (t === "readAlong" && s.followAlong) section.append(s.followAlong);
    else if (t === "readAlong" && !s.busy)
      section.append(notice("进入儿童工作区后可以录下本页跟读。"));
    const form = el("form"),
      label = el(
        "label",
        t === "readAlong"
          ? "跟读笔记"
          : t === "question"
            ? "我的回答"
            : t === "expression"
              ? "我想说"
              : "我的故事",
      );
    label.htmlFor = "reading-draft";
    const area = el("textarea");
    area.id = label.htmlFor;
    area.rows = 4;
    area.value = s.value;
    area.dataset.focus = "editor";
    area.disabled = s.busy;
    const save = el("button", undefined, "primary");
    save.type = "submit";
    save.append(icon("floppy-disk"), "保存草稿");
    const count = el("small", "", "counter");
    const update = () => {
      const value = area.value.trim().normalize("NFC"),
        size = [...value].length;
      count.textContent = `${size} / 2000`;
      save.disabled = s.busy || s.pending || size > 2000 || value === s.saved;
    };
    update();
    area.addEventListener("input", () => {
      s.input(area.value);
      update();
    });
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      if (!save.disabled) s.save();
    });
    form.append(label, area, count, save);
    section.append(form);
    frag.append(section);
  }
  if (s.message) frag.append(notice(s.message));
  if (s.pending) frag.append(action(s.retryLabel, s.retry, "secondary", "arrow-clockwise"));
  return frag;
}
