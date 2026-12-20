// Components consume CSS variables from this registry. New themes and backgrounds stay here.
export const defaultTheme = 'eclipse';
export const themes = {
  eclipse: { label: 'Затмение', accent: '#e5a0ff', background: '#09070c', surface: '#110d16', elevated: '#271c30', ink: '#1b0724' },
  violet: { label: 'Фиолетовый', accent: '#bc9bff', background: '#111018', surface: '#181722', elevated: '#231f30', ink: '#1b112d' },
  green: { label: 'Зелёный', accent: '#ccf047', background: '#0d100a', surface: '#171b10', elevated: '#252b18', ink: '#161d08' },
  red: { label: 'Бордовый', accent: '#f69ea9', background: '#191013', surface: '#22171a', elevated: '#302024', ink: '#2a1117' },
  black: { label: 'Графит', accent: '#c5ccd9', background: '#101215', surface: '#181b20', elevated: '#232730', ink: '#111722' },
};
export const backgrounds = {
  soft: { label: 'Плавная' },
  static: { label: 'Статичная' },
  off: { label: 'Выключена' },
};
export const pixelScenes = {
  orbit: { label: 'Орбита', description: 'Пиксельные кольца' },
  horizon: { label: 'Горизонт', description: 'Плавная волна' },
  meter: { label: 'Спектр', description: 'Световой эквалайзер' },
};
export function themeVariables(key) {
  const theme = themes[key] ?? themes[defaultTheme];
  return {
    '--accent': theme.accent, '--base': theme.background, '--surface': theme.surface,
    '--raised': theme.elevated, '--accent-ink': theme.ink,
  };
}
