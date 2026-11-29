// Components consume CSS variables from this registry. New themes and backgrounds stay here.
export const defaultTheme = 'green';
export const themes = {
  violet: { label: 'Фиолетовый', accent: '#bc9bff', background: '#111018', surface: '#181722', elevated: '#231f30', ink: '#1b112d' },
  green: { label: 'Зелёный', accent: '#91e4ab', background: '#0e1613', surface: '#151f1a', elevated: '#1e2b23', ink: '#112219' },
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
