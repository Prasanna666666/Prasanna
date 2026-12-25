"""Portable execution of the actual Home speech JS against synthetic DOM/audio interfaces.
No microphone, provider or external network is touched.
"""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from atlas_voice_web import VOICE_PANEL_SCRIPT

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node unavailable for portable recording script test")

HARNESS = r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
const events = [], nodes = new Map(), callbacks = {};
class Element {
  constructor() {
    this.value=''; this.textContent=''; this.hidden=true; this.disabled=false;
    this.checked=false; this.children=[]; this.readOnly=false;
  }
  replaceChildren(){this.children=[]}
  appendChild(x){this.children.push(x)}
  focus(){}
  dispatchEvent(){}
  querySelector(name){return node(name)}
}
function node(name) {if (!nodes.has(name)) nodes.set(name,new Element());return nodes.get(name)}
const panel = new Element(), outer = new Element();
outer.open = true; outer.addEventListener=(name,cb)=>callbacks['outer-'+name]=cb;
panel.closest=name=>name==='details.voice-tools'?outer:null;
const question=node('#home-ask input[name=q]');
question.value='Already typed';
let proc, delay=false, permissionResolve;
const track={stop(){events.push('track-stopped')},addEventListener(){}};
const stream={getTracks(){return [track]}};
const navigator={mediaDevices:{getUserMedia(c){
  events.push(['mic',c.audio,c.video]);
  if(delay) return new Promise(resolve=>{permissionResolve=resolve});
  return Promise.resolve(stream);
}}};
function audioNode(){return {connect(){},disconnect(){}}}
class Audio {
  constructor(){this.sampleRate=8000;this.destination=audioNode()}
  resume(){return Promise.resolve()}
  close(){events.push('context-closed');return Promise.resolve()}
  createMediaStreamSource(){return audioNode()}
  createScriptProcessor(){proc=audioNode();return proc}
  createGain(){return {...audioNode(),gain:{value:1}}}
}
const document={
  getElementById(){return panel},querySelector:name=>node(name),
  createElement:()=>new Element(),createTextNode:text=>({textContent:text}),
  addEventListener:(name,cb)=>callbacks[name]=cb,hidden:false
};
async function fetch(path,options){
  if(path==='/voice/listen'){
    const bytes=new Uint8Array(await options.body.arrayBuffer());
    events.push(['listen',String.fromCharCode(...bytes.slice(0,4)),bytes.length,events.includes('track-stopped')]);
    return {ok:true,json:async()=>({status:'needs_review',draft_id:'fixture-draft',text:'pay 250',
      segments:[{text:'pay',confidence:.95},{text:'250',confidence:.4}],uncertain:[1],confirm:[1]})};
  }
  if(path==='/voice/review'){
    events.push(['review',options.body.get('text'),options.body.get('edited'),options.body.get('confirmed')]);
    return {ok:true,json:async()=>({status:'accepted',text:options.body.get('text')})};
  }
  if(path==='/voice/discard'){
    events.push(['discard',options.body.get('draft_id')]);
    return {ok:true,json:async()=>({status:'discarded'})};
  }
  throw Error('Unexpected nonlocal request');
}
const window={AudioContext:Audio,addEventListener:(name,cb)=>callbacks[name]=cb};
const context=vm.createContext({window,document,navigator,fetch,Blob,URLSearchParams,ArrayBuffer,DataView,
  Int16Array,Number,Math,String,Event:class{},setTimeout:()=>1,clearTimeout(){}});
vm.runInContext(SCRIPT,context);
const tick=()=>new Promise(setImmediate);
const click=async name=>{await node('#v-'+name).onclick();await tick();};
const sample=n=>proc.onaudioprocess({inputBuffer:{getChannelData(){return new Float32Array(n).fill(.25)}}});
const counts=kind=>events.filter(e=>Array.isArray(e)&&e[0]===kind);
(async()=>{
  assert.deepEqual(events,[]);
  await click('start');sample(120);await click('stop');
  assert.deepEqual(counts('listen'),[['listen','RIFF',284,true]]);
  assert.equal(node('#v-text').value,'pay 250');
  assert.equal(question.value,'Already typed');
  await click('accept');
  assert.equal(counts('review').length,0);
  assert.match(node('#v-status').textContent,/Check marked words/);
  node('#v-text').value='pay 205';await click('accept');
  assert.deepEqual(counts('review'),[['review','pay 205','1',null]]);
  assert.equal(question.value,'Already typed pay 205');
  await click('start');sample(50);await click('cancel');
  assert.equal(counts('listen').length,1);
  delay=true;
  const waiting=click('start');
  await tick();await click('cancel');
  permissionResolve(stream);await waiting;
  assert.equal(events.filter(x=>x==='track-stopped').length,3);
  assert.equal(counts('listen').length,1);
  delay=false;await click('start');sample(480000);
  assert.match(node('#v-status').textContent,/Limit reached/);
  assert.equal(counts('listen').length,1);
  await click('read');
  assert.equal(counts('listen').length,2);
  await click('drop');
  assert.deepEqual(counts('discard'),[['discard','fixture-draft']]);
  assert.equal(question.value,'Already typed pay 205');
  // Closing the native details control is an ordinary way to leave the mic panel.
  const closedBefore=events.filter(x=>x==='track-stopped').length;
  await click('start');sample(20);outer.open=false;callbacks['outer-toggle']();
  assert.equal(events.filter(x=>x==='track-stopped').length,closedBefore+1);
  assert.match(node('#v-status').textContent,/Microphone off/);
  assert.equal(counts('listen').length,2);
  outer.open=true;await click('start');sample(20);await click('stop');
  assert.equal(node('#v-review').hidden,false);
  callbacks.pagehide();await tick();
  assert.equal(node('#v-review').hidden,true);
  assert.equal(node('#v-text').value,'');
  assert.equal(counts('discard').length,2);
  console.log('voice script passed');
})().catch(err=>{console.error(err);process.exitCode=1});
"""


def test_recording_script_explicit_capture_review_and_discard():
    result = subprocess.run(
        [NODE, "-"],
        input="const SCRIPT=" + json.dumps(VOICE_PANEL_SCRIPT) + ";\n" + HARNESS,
        text=True,
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "voice script passed" in result.stdout
