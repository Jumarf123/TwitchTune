// lirik.web.id sometimes wraps each individual line in its own paragraph.
// Format only at display time so saved copies benefit without rewriting the lyrics.
export function lirikSections(text) {
  const sections = [];
  let section = { heading: '', artist: '', lines: [] };
  let gap = 0;
  function flush() {
    const { heading, artist, lines } = section;
    if (!heading && !lines.length) return;
    const gaps = lines.slice(1).filter(line => line.gap).length;
    const doubled = gaps > 0 && gaps >= (lines.length - 1) * 0.7;
    const stanzas = [];
    let run = [];
    function stanza() {
      if (!run.length) return;
      // Give long unbroken passages a breathing space without stranding a single line.
      if (run.length >= 7) {
        for (let i = 0; i < run.length; i += 4) {
          if (run.length - i <= 5) { stanzas.push(run.slice(i)); break; }
          stanzas.push(run.slice(i, i + 4));
        }
      } else stanzas.push(run);
      run = [];
    }
    for (const line of lines) {
      if (line.gap > (doubled ? 1 : 0)) stanza();
      run.push(line.text);
    }
    stanza();
    sections.push({ heading, artist, stanzas });
  }
  for (const raw of text.split(/\r\n?|\n/)) {
    const line = raw.trim();
    if (!line) { gap++; continue; }
    const header = line.match(/^\[([^\[\]\n]{1,140})\]$/u);
    if (header) {
      flush();
      const [name, artist = ''] = header[1].split(/\s*(?:[:：]|\|)\s*(.*)/u);
      const heading = name.trim().replace(/^\p{Ll}/u, c => c.toUpperCase());
      section = { heading, artist: artist.trim(), lines: [] };
    } else section.lines.push({ text: line, gap });
    gap = 0;
  }
  flush();
  return sections;
}
