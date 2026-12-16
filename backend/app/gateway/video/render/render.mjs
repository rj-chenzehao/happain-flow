import {existsSync} from 'node:fs';
import {cp, mkdir, mkdtemp, readFile, readdir, rm, writeFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import {dirname, join, resolve} from 'node:path';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {fileURLToPath} from 'node:url';

const [mode, inputPath, outputPath, ffmpeg] = process.argv.slice(2);
if (!['interactive', 'preview', 'final'].includes(mode) || !inputPath || !outputPath || !ffmpeg) {
  throw new Error('Usage: render.mjs <interactive|preview|final> <input> <output> <ffmpeg>');
}

const localRoot = fileURLToPath(new URL('./node_modules', import.meta.url));
const globalRoot = join(
  dirname(process.execPath), process.platform === 'win32' ? 'node_modules' : '../lib/node_modules',
);
const modulesRoot = resolve(process.env.HAPPAIN_VIDEO_NODE_MODULES || (existsSync(localRoot) ? localRoot : globalRoot));
const requireFromRunner = createRequire(import.meta.url);
const requirePackage = (name) => requireFromRunner(join(modulesRoot, name));
const {bundle} = requirePackage('@remotion/bundler');
const {renderMedia, renderStill, selectComposition} = requirePackage('@remotion/renderer');
const {build, transform} = requirePackage('esbuild');
const input = resolve(inputPath);
const output = resolve(outputPath);
const work = await mkdtemp(join(tmpdir(), 'happain-video-'));
try {
  const source = work + '/src';
  const publicDir = work + '/public';
  const id = 'KnowledgeVideo';
  await mkdir(source, {recursive: true});
  await mkdir(publicDir, {recursive: true});
  const spec = JSON.parse(await readFile(input + '/spec.json', 'utf8'));
  await cp(input + '/src', source, {recursive: true});
  if (mode === 'interactive') {
    const files = await readdir(source, {recursive: true});
    for (const file of files.filter((name) => name.endsWith('.tsx'))) {
      await transform(await readFile(source + '/' + file, 'utf8'), {loader: 'tsx', sourcefile: file});
    }
  }
  await cp(input + '/bgm.wav', publicDir + '/bgm.wav');
  const aliases = Object.fromEntries(['react', 'react-dom', 'remotion', '@remotion/player'].map((name) => [name, join(modulesRoot, name)]));
  const webpackOverride = (config) => ({...config, resolve: {...config.resolve, alias: {...config.resolve?.alias, ...aliases}}});
  const encodedSpec = JSON.stringify(spec);
  const imports = 'import React from "react"; import {AbsoluteFill, Audio, staticFile} from "remotion"; import Video from "./Video";';
  const composition = 'const spec=' + encodedSpec + '; export const Film = () => <AbsoluteFill><Video {...spec}/><Audio src={document.getElementById("preview-audio")?.dataset.src || staticFile("bgm.wav")}/></AbsoluteFill>;';
  await writeFile(source + '/Film.tsx', imports + composition);
  await writeFile(source + '/render-entry.tsx', 'import React from "react"; import {registerRoot, Composition} from "remotion"; import {Film} from "./Film"; const spec=' + encodedSpec + ';registerRoot(() => <Composition id="KnowledgeVideo" component={Film} durationInFrames={spec.durationInFrames} fps={30} width={spec.width} height={spec.height}/>);');
  const renderBundle = await bundle({entryPoint: source + '/render-entry.tsx', publicDir, outDir: work + '/bundle', webpackOverride, rootDir: work});
  const browser = {browserExecutable: process.env.HAPPAIN_VIDEO_CHROME || process.env.CHROME_PATH, chromiumOptions: {gl: 'swangle'}};
  const selected = await selectComposition({serveUrl: renderBundle, id, ...browser});
  if (mode === 'interactive') {
    await renderStill({serveUrl: renderBundle, composition: selected, frame: Math.min(30, spec.durationInFrames - 1), output: output + '/poster.png', ...browser});
    await writeFile(source + '/preview-entry.tsx', 'import React from "react";import {createRoot} from "react-dom/client";import {Player} from "@remotion/player";import {Film} from "./Film";const spec=' + encodedSpec + ';createRoot(document.getElementById("root")).render(<Player component={Film} durationInFrames={spec.durationInFrames} fps={30} compositionWidth={spec.width} compositionHeight={spec.height} style={{width:"100%",height:"100vh"}} controls/>);');
    const bundled = await build({entryPoints:[source + '/preview-entry.tsx'], alias: aliases, nodePaths: [modulesRoot], bundle:true, write:false, platform:'browser', minify:true, loader:{'.css':'empty'}, define:{'process.env.NODE_ENV':'"production"'}});
    const compact = work + '/preview.mp3';
    await promisify(execFile)(ffmpeg, ['-v','error','-i',input + '/bgm.wav','-b:a','96k',compact]);
    const audio = (await readFile(compact)).toString('base64');
    await mkdir(output + '/player', {recursive:true});
    const js = bundled.outputFiles[0].text.replace(/<\/script/gi, () => '<' + String.fromCharCode(92) + '/script');
    await writeFile(output + '/player/index.html', '<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Remotion</title><style>body{margin:0;background:#101012}</style><div id="root"></div><div hidden id="preview-audio" data-src="data:audio/mpeg;base64,'+audio+'"></div><script>'+js+'</script></html>');
  } else {
    await renderMedia({serveUrl: renderBundle, composition: selected, codec: 'h264', audioCodec: 'aac',
      outputLocation: output + '/video.mp4', crf: mode === 'preview' ? 24 : 17,
      scale: mode === 'preview' ? 2 / 3 : 1, concurrency: 2, offthreadVideoThreads: 2,
      x264Preset: mode === 'preview' ? 'veryfast' : 'medium', ...browser});
  }
} finally {
  await rm(work, {recursive: true, force: true});
}
