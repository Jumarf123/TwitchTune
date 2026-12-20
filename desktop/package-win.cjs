const { packager } = require('@electron/packager');
const { access } = require('node:fs/promises');
const { join, resolve } = require('node:path');

const root = resolve(__dirname, '..');
const engine = join(root, 'build', 'desktop-engine', 'TwitchTuneWeb');
const renderer = join(root, 'web', 'dist');
const icon = join(root, 'assets', 'twitchtune.ico');

async function run() {
  await Promise.all([access(join(engine, 'twitchtune_EU.exe')), access(join(engine, 'twitchtune_RU.exe')),
    access(join(renderer, 'index.html'))]);
  const outputs = await packager({
    dir: __dirname, name: 'TwitchTune', executableName: 'TwitchTune',
    out: join(root, 'dist'), platform: 'win32', arch: 'x64',
    electronVersion: require('./package.json').devDependencies.electron,
    asar: true, overwrite: true, prune: false,
    icon,
    win32metadata: { CompanyName: 'BREDIKTUNE', FileDescription: 'BREDIKTUNE', ProductName: 'BREDIKTUNE' },
    ignore: (file) => /^\/(?:node_modules|test)(?:\/|$)/.test(file) ||
      /(?:\.test\.cjs|\/package-lock\.json|\/package-win\.cjs)$/.test(file),
    extraResource: [engine, renderer, icon],
  });
  for (const folder of outputs) console.log(join(folder, 'TwitchTune.exe'));
}

run().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
