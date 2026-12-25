"""Portable execution of the actual local playback script against synthetic audio/DOM adapters."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from atlas_speech_playback_web import PLAYBACK_SCRIPT

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node unavailable for portable playback-script test")

HARNESS = r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
const events=[], nodes=new Map();
class Element {
  constructor(){this.listeners={};this.hidden=true;this.disabled=false;this.textContent='';this.src='';}
  addEventListener(type,cb){(this.listeners[type] ||= []).push(cb)}
  async fire(type){await Promise.all((this.listeners[type]||[]).map(cb=>cb()));await new Promise(setImmediate);}
  pause(){events.push('audio-paused');(this.listeners.pause||[]).forEach(f=>f());}
  load(){}
  removeAttribute(){this.src='';}
  play(){events.push('audio-played');(this.listeners.playing||[]).forEach(f=>f());return Promise.resolve();}
}
function node(name){if(!nodes.has(name))nodes.set(name,new Element());return nodes.get(name);}
const panel={dataset:{conversation:'conversation-123',answer:'answer-123',maxBytes:'20971520'},classList:{contains:()=>true},querySelector:node};
const document={currentScript:{previousElementSibling:panel},addEventListener(){},hidden:false};
const window={addEventListener(){}};
let deferred=false, resolveAudio;
async function fetch(path,options){
  if(path==='/voice/playback'){
    events.push(['prepare',options.body.get('conversation_id'),options.body.get('answer_id')]);
    if(deferred)await new Promise(resolve=>{resolveAudio=resolve});
    return {ok:true,headers:{get:()=> 'audio/wav'},blob:async()=>new Blob([new Uint8Array(100)],{type:'audio/wav'})};
  }
  if(path==='/voice/playback/stop'){
    events.push(['stop',options.body.get('operation_id')]);return {ok:true};
  }
  throw Error('Unexpected nonlocal request');
}
const URL={createObjectURL(){events.push('url-created');return 'blob:fixture';},revokeObjectURL(){events.push('url-revoked');}};
const ctx=vm.createContext({window,document,fetch,URL,URLSearchParams,Blob,AbortController,Uint8Array,Number,String,
  crypto:require('node:crypto').webcrypto,Array});
vm.runInContext(SCRIPT,ctx);
(async()=>{
  assert.deepEqual(events,[]);
  await node('.play-answer').fire('click');
  assert.deepEqual(events[0],['prepare','conversation-123','answer-123']);
  assert(events.includes('audio-played')&&events.includes('url-created')&&!node('audio').hidden);
  await node('.stop-answer').fire('click');
  assert(events.includes('audio-paused')&&events.includes('url-revoked')&&node('audio').hidden);
  assert.match(node('.playback-status').textContent,/conversation is unchanged/);
  const oldPlayed=events.filter(e=>e==='audio-played').length;
  deferred=true;const waiting=node('.play-answer').fire('click');
  await new Promise(setImmediate);
  await node('.stop-answer').fire('click');
  resolveAudio();await waiting;
  assert.equal(events.filter(e=>e==='audio-played').length,oldPlayed);
  assert.equal(events.filter(e=>Array.isArray(e)&&e[0]==='stop').length,2);
  console.log('playback script passed');
})().catch(err=>{console.error(err);process.exitCode=1});
"""


def test_playback_script_owner_click_stop_and_late_result():
    result = subprocess.run(
        [NODE, "-"],
        input="const SCRIPT=" + json.dumps(PLAYBACK_SCRIPT) + ";\n" + HARNESS,
        text=True,
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "playback script passed" in result.stdout
