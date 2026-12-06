// Every user-visible string, in Bulgarian (the default) and English. The language comes from
// ?lang=bg|en in the address, else the last choice (localStorage), else Bulgarian. The hash is
// left alone: it holds the labeled words.
(() => {
"use strict";
const plural = (n, one, many) => n === 1 ? one : many;  // integers only; any fraction takes the plural

const STRINGS = {
  bg: {
    locale: "bg-BG",
    title: "Думи, твърде дълги или къси за честотата си",
    description: "Интерактивна графика на българските думи по дължина и честота.",
    searchPlaceholder: "Търсене на дума…",
    suggestions: "Предложения",
    resetView: "Начален изглед",
    zoomLabels: "Надписи",
    zoomLabelsTitle: "Надписи, които се появяват при увеличение",
    explore: "Разгледайте думите",
    length: "Дължина",
    howCommon: "Колко често се среща",
    lenLo: "Най-малка дължина", lenHi: "Най-голяма дължина",
    freqLo: "Най-ниска честота", freqHi: "Най-висока честота",
    familiar: "Само познати думи",
    filterReset: "Нулиране",
    tooLong: "Твърде дълги", tooShort: "Твърде къси",
    emptyList: "Няма думи в този диапазон",
    credit: "по идея на shivers.dev",
    otherLang: "en", otherLangName: "English",
    methodTitle: "Методология",
    byline: "Този раздел е написан от Claude Opus 5.5",
    close: "Затвори",
    // Canvas
    axisY: "Дължина на думата",
    axisX: "Честота (на милион думи)",
    // Numbers: "12 хил.", "1,2 млн."
    thousands: x => `${x} хил.`,
    millions: x => `${x} млн.`,
    // Sliders
    letters: n => `${n} ${plural(n, "буква", "букви")}`,
    lettersWord: "букви",
    anyLength: "Всякаква дължина",
    lenAtLeast: n => `${n}+ букви`,
    lenRange: (a, b) => `${a}–${b} букви`,
    rate: x => `1 на ${x}`,
    anyFreq: "Всякаква честота",
    freqAtLeast: r => `${r} думи или по-често`,
    freqAtMost: r => `${r} думи или по-рядко`,
    freqAbout: r => `Около ${r} думи`,
    freqRange: (a, b) => `От ${a} до ${b} думи`,
    // Lists: "9 срещу 7,3"
    listVs: (len, avg) => `${len} срещу ${avg}`,
    // Tooltips. Дума is feminine: по-дълга, по-къса.
    longer: "по-дълга", shorter: "по-къса",
    verdict: (a, dir) => a < 2 ? `Малко ${dir}` : a < 4 ? dir[0].toUpperCase() + dir.slice(1) : `Много ${dir}`,
    verdictRest: " за честотата си",
    typical: "Обичайна дължина за честотата си",
    tipLength: "Дължина",
    tipAvg: "Средно при тази честота",
    tipFreq: "Честота",
    perMillion: x => `${x} на милион`,
    lineHead: avg => `Средно ${avg} букви`,
    lineSub: (x, one) => `при думите, срещани около ${x} ${one ? "път" : "пъти"} на милион`,
    // Messages
    nudge: "Използвайте два пръста, за да местите графиката",
    notInList: q => `„${q}“ не е в списъка с думи.`,
    aboveTop: (w, letters) => `„${w}“ (${letters}) е над горния край на графиката.`,
    showWord: w => `Покажи „${w}“`,
    removeLabel: w => `Премахни надписа на „${w}“`,
    more: n => `+${n} още`,
    clearAll: "Изчисти",
    source: "Източник: собствен корпус · БГ Офис",
  },
  en: {
    locale: "en-US",
    title: "Bulgarian words too long, or too short, for how common they are",
    description: "Interactive graph of Bulgarian words by length and frequency.",
    searchPlaceholder: "Find a word…",
    suggestions: "Suggestions",
    resetView: "Reset view",
    zoomLabels: "Zoom labels",
    zoomLabelsTitle: "Names that appear as you zoom in",
    explore: "Explore the words",
    length: "Length",
    howCommon: "How common",
    lenLo: "Shortest length", lenHi: "Longest length",
    freqLo: "Rarest frequency", freqHi: "Most common frequency",
    familiar: "Familiar words only",
    filterReset: "Reset",
    tooLong: "Too long", tooShort: "Too short",
    emptyList: "No words in this range",
    credit: "after shivers.dev",
    otherLang: "bg", otherLangName: "Български",
    methodTitle: "Methodology",
    byline: "This section written by Claude Opus 5.5",
    close: "Close",
    axisY: "Word length",
    axisX: "Word frequency (per million words)",
    thousands: x => `${x}k`,
    millions: x => `${x} million`,
    letters: n => `${n} ${plural(n, "letter", "letters")}`,
    lettersWord: "letters",
    anyLength: "Any length",
    lenAtLeast: n => `${n}+ letters`,
    lenRange: (a, b) => `${a}–${b} letters`,
    rate: x => `1 in ${x}`,
    anyFreq: "Any frequency",
    freqAtLeast: r => `${r} words or more often`,
    freqAtMost: r => `${r} words or rarer`,
    freqAbout: r => `About ${r} words`,
    freqRange: (a, b) => `${a} to ${b} words`,
    listVs: (len, avg) => `${len} vs ${avg}`,
    longer: "longer", shorter: "shorter",
    verdict: (a, dir) => a < 2 ? `A little ${dir}` : a < 4 ? dir[0].toUpperCase() + dir.slice(1) : `Much ${dir}`,
    verdictRest: " than words this frequent",
    typical: "About typical for words this frequent",
    tipLength: "Length",
    tipAvg: "Avg. at this frequency",
    tipFreq: "Frequency",
    perMillion: x => `${x} per million`,
    lineHead: avg => `${avg} letters on average`,
    lineSub: (x, one) => `for words used about ${x} ${one ? "time" : "times"} per million`,
    nudge: "Use two fingers to move the chart",
    notInList: q => `“${q}” isn't in the word list.`,
    aboveTop: (w, letters) => `“${w}” (${letters}) is above the top of the chart.`,
    showWord: w => `Show ${w}`,
    removeLabel: w => `Remove ${w} label`,
    more: n => `+${n} more`,
    clearAll: "Clear all",
    source: "Source: own corpus · BG Office",
  },
};

let lang = null;
try { const q = new URLSearchParams(location.search).get("lang"); if (q in STRINGS) lang = q; } catch { /* no query */ }
try {
  if (lang) localStorage.setItem("wl-lang", lang);
  else { const s = localStorage.getItem("wl-lang"); if (s in STRINGS) lang = s; }
} catch { /* storage blocked */ }
lang = lang || "bg";
const T = STRINGS[lang];

// Static text in the page.
document.documentElement.lang = lang;
document.title = T.title;
document.querySelector('meta[name="description"]').setAttribute("content", T.description);
for (const el of document.querySelectorAll("[data-t]")) el.textContent = T[el.dataset.t];
for (const el of document.querySelectorAll("[data-ta]"))
  for (const pair of el.dataset.ta.split(",")) { const [attr, key] = pair.split(":"); el.setAttribute(attr, T[key]); }

// The other language: same page and labeled words, the other ?lang.
const link = document.getElementById("lang-link");
link.textContent = T.otherLangName;
link.lang = link.hreflang = T.otherLang;
const target = () => {
  const p = new URLSearchParams(location.search); p.set("lang", T.otherLang);
  return `${location.pathname}?${p}${location.hash}`;
};
link.href = target();
link.addEventListener("click", e => {
  e.preventDefault();
  try { localStorage.setItem("wl-lang", T.otherLang); } catch { /* storage blocked */ }
  location.href = target();
});

window.WL_I18N = { lang, t: T, locale: T.locale };
})();
