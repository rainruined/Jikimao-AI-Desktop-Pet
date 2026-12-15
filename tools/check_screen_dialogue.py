"""Offline check of a built or deployed UI, Silero, SenseVoice and watch command handshake.

Only synthesized speech and a generated canvas enter the test. The recognizer,
WebSocket handlers, first-frame/stop protocol and renderer are real. Speaker
identity and the model reply are fixtures. No microphone or desktop access.
"""
import argparse
import asyncio
import base64
from contextlib import ExitStack
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import wave

import numpy as np
import sherpa_onnx
import websockets

import check_desktop_session as smoke

SERVER = smoke.ROOT / "body/jikimao-server"
sys.path[:0] = [str(SERVER / "src"), str(SERVER)]
UID = "simulated-watch-request"


def audio_inputs():
    from jikimao_server.tts import windows_voice as win

    speakers = {}
    for voice in win.list_voices():
        speakers.setdefault(voice["language"], voice["id"])
    pairs = [
        ("zh", "一起来看番吧。", "好的，今天就到这里。"),
        ("zh", "帮我看看。", "关闭看屏幕。"),
    ]
    if "ja" in speakers:
        pairs.append(("ja", "じゃあ、一緒にアニメを見よう。", "はい、今日はここまでにしよう。おやすみ。"))
    clips = []
    for language, text in ((lang, line) for lang, *lines in pairs for line in lines):
        pcm = win._in_com(win._synthesize, speakers[language], text, 0)
        dst = BytesIO()
        with wave.open(dst, "wb") as out:
            out.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
            out.writeframes(pcm)
        clips.append(base64.b64encode(dst.getvalue()).decode())
    return clips


def desktop(url, clips, dist, staging_root):
    fixture = "const NativeSocket=window.WebSocket;\n" + smoke.FIXTURE.replace(
        "const fake=context.createMediaStreamDestination().stream;",
        "window.dest=context.createMediaStreamDestination();const fake=dest.stream;",
    ).replace("    const msg=JSON.parse(s);", """
    const msg=JSON.parse(s);
    if(window.pipe?.readyState===1 && ["mic-audio-data","mic-audio-end","jikimao-watch-state","jikimao-watch-frame","ai-speak-signal"].includes(msg.type)){
      pipe.send(s);
    }""") + r"""
window.results=[];window.commentReplies=[];window.signals=0;
window.petApi={onPetAction(cb){window.petAction=cb;return ()=>{window.petAction=null}},getScreenSourceId:async()=>"screen:fixture",updateComponentHover(){},clearHover(){},setOverlayOpen(){}};
window.begin=async url=>{
  window.pipe=new NativeSocket(url);
  pipe.onmessage=ev=>{
    const msg=JSON.parse(ev.data);
    if(msg.type==="qa"){
      results.push(msg);return;
    }
    if(msg.type==="qa-auto"){commentReplies.push(msg);return;}
    if(msg.type==="jikimao-request-watch-comment")signals++;
    if(["jikimao-screen","jikimao-request-watch-comment"].includes(msg.type))ws.emit(msg);
  };
  await new Promise((resolve,reject)=>{pipe.onopen=resolve;pipe.onerror=reject});
};
window.speak=async encoded=>{
  await context.resume();
  const sound=await context.decodeAudioData(Uint8Array.from(atob(encoded),c=>c.charCodeAt(0)).buffer);
  const src=context.createBufferSource();src.buffer=sound;src.connect(dest);
  src.start();
};
"""
    js = smoke.STARTUP.split("  result.micOn =")[0].replace(
        "const wc = win.webContents;", "const wc = win.webContents;wc.setAudioMuted(true);"
    ).replace("cancel:/^", "cancel:details.url!==__URL__ && /^") + r"""
  if(!await until("!!window.dest && !!window.ws && !!document.querySelector('[title=关闭麦克风]')"))return finish(2);
  await js("begin("+JSON.stringify(__URL__)+")");
  const clips=__CLIPS__;
  for (const clip of clips) {
    const i=await js("results.length");
    await js("speak("+JSON.stringify(clip)+")");
    if(!await until("results.length>"+i)) break;
    await delay(250);
    if(i===0) {
      await js("pipe.send(JSON.stringify({type:'qa-clock'}))");
      if(!await until("commentReplies.length===1 && signals===1")) break;
      await delay(350);
      result.comment=await js("commentReplies[0]");
    }
  }
  result.turns=await js("results");
  result.media=await js("({...stats,ended:window.testTrack?.readyState==='ended'})");
  const matched=result.turns.length===clips.length && result.turns.every((turn,i)=>
    i%2===0 ? turn.status==="visible"&&turn.image : turn.status==="stopped"&&!turn.image);
  await js("petAction('toggle-watch');true");
  if(!await until("stats.sharing && window.testTrack?.readyState==='live'"))return finish(6);
  await js("petAction('stop-watch');petAction('stop-watch');true");
  await delay(450);
  result.tray=await js("!stats.sharing && window.testTrack?.readyState==='ended' && stats.screen==="+(clips.length/2+1));
  finish(result.tray && matched && result.comment?.hook && result.comment?.image && result.comment?.fresh &&
    result.comment?.skippedPrivate && result.media.ended&&!result.media.sharing&&!result.media.prompts&&
    result.media.screen===clips.length/2 ? 0 : 3);
}).catch(error=>{result.failure=String(error).slice(0,180);finish(4)});
setTimeout(()=>finish(5),66000);
"""
    js = js.replace("__URL__", json.dumps(url)).replace("__CLIPS__", json.dumps(clips))
    return smoke.main(startup=True, fixture=fixture, program=js, timeout=72, dist=dist, staging_root=staging_root)


async def run(dist=None, staging_root=None):
    from jikimao_server import jikimao_watch_memory as watch, mic_filter
    from jikimao_server.conversations import conversation_handler as ch, single_conversation as single
    from jikimao_server.message_handler import message_handler
    from jikimao_server.conversations.watch_command import clear_watch_context
    from jikimao_server.websocket_handler import WebSocketHandler

    clips = audio_inputs()
    recog = sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model="models/asr-models/model.int8.onnx", tokens="models/asr-models/tokens.txt",
        use_itn=True, num_threads=4, provider="cpu")
    path = "/" + secrets.token_hex(16)

    async def transcribe(x):
        stream = recog.create_stream()
        stream.accept_waveform(16000, x)
        recog.decode_streams([stream])
        print("ASR", stream.result.text, flush=True)
        return stream.result.text

    async def session(ws):
        if ws.path != path:
            return

        fresh_signal = False

        async def local_reply(context, text, pair, metadata):
            assert metadata.get("watch_command") == "stopped"
            assert pair == single._stop_reply(metadata)
            await ws.send(json.dumps({"type": "qa", "status": metadata["watch_command"],
                                      "image": bool(last_batch.images)}))
            if False:
                yield

        last_batch = None
        original_batch = single.create_batch_input

        def capture(**kwargs):
            nonlocal last_batch
            last_batch = original_batch(**kwargs)
            return last_batch

        async def reply(batch):
            if batch.metadata.get("proactive_speak"):
                await ws.send(json.dumps({
                    "type": "qa-auto", "hook": batch.metadata.get("watch_hook") == "反差",
                    "image": bool(batch.images and batch.images[0].data.startswith("data:image/jpeg")),
                    "skippedPrivate": bool(batch.metadata.get("skip_memory") and batch.metadata.get("skip_history")),
                    "fresh": fresh_signal,
                }))
                return
            await ws.send(json.dumps({"type":"qa", "status":batch.metadata.get("watch_command"),
                                       "image":bool(batch.images and batch.images[0].data.startswith("data:image/jpeg"))}))
            if False:
                yield

        stack.enter_context(patch.object(single, "_local_reply", local_reply))
        stack.enter_context(patch.object(single, "create_batch_input", capture))
        sock = SimpleNamespace(send_text=ws.send)
        handler = WebSocketHandler(None)
        handler.received_data_buffers[UID] = np.array([], dtype=np.float32)
        handler.client_connections[UID] = sock
        handler.client_contexts[UID] = SimpleNamespace(
            agent_engine=SimpleNamespace(chat=reply), mcp_client=None,
            system_config=SimpleNamespace(tool_prompts={}),
            asr_engine=SimpleNamespace(async_transcribe_np=transcribe), tts_engine=None, translate_engine=None,
            live2d_model=None, history_uid="", character_config=SimpleNamespace(
                conf_uid="jikimao_001", human_name="fixture", character_name="fixture", avatar=""))
        try:
            async for raw in ws:
                msg = json.loads(raw)
                if msg.get("type") == "qa-clock":
                    # Advance just this synthetic session. The desktop must return
                    # its own frame and permission, not the 2.5 s legacy fallback.
                    sess = watch._session(UID)
                    assert sess and sess.shared and sess.pending_frames
                    sess.last_conversation_at = time.time() - 110
                    await watch._run_observe_tick(sess)
                    await watch._comment_tick(sess, time.time())
                    continue
                if msg.get("type") == "ai-speak-signal":
                    fresh_signal = bool(msg.get("images") and msg.get("token"))
                elif msg.get("type") not in ("mic-audio-data","mic-audio-end","jikimao-watch-state","jikimao-watch-frame"):
                    return
                message_handler.handle_message(UID, msg)
                await handler._route_message(sock, UID, msg)
        except websockets.ConnectionClosed:
            pass
        finally:
            ch.clear_input_state(UID)
            clear_watch_context(UID)
            watch.cleanup_client(UID)
            message_handler.cleanup_client(UID)

    with ExitStack() as stack:
        stack.enter_context(patch.object(watch, "_sessions", {}))
        stack.enter_context(patch.object(watch, "_call_observer_llm",
            AsyncMock(return_value=("原本最后出发的选手这回跑到最前面。", 3, "反差", ""))))
        stack.enter_context(patch.object(watch, "_get_foreground_window_title", return_value=""))
        capture = stack.enter_context(patch.object(watch, "jikimao_desktop_audio"))
        capture.peek_clip.return_value = None
        stack.enter_context(patch.object(ch, "jikimao_desktop_audio"))
        stack.enter_context(patch.object(watch.jikimao_anime_memory, "schedule_record_session"))
        stack.enter_context(patch.object(single.jikimao_reminders, "bump_owner_turn"))
        stack.enter_context(patch.object(single, "finalize_conversation_turn", AsyncMock()))
        stack.enter_context(patch.object(mic_filter, "classify", AsyncMock(
            return_value=SimpleNamespace(decision="owner", score=.9, threshold=.4))))
        stack.enter_context(patch.object(mic_filter, "report", AsyncMock()))
        async with websockets.serve(session,"127.0.0.1",0) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}{path}"
            return await asyncio.to_thread(desktop, url, clips, dist, staging_root)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, help="Use this Vite build instead of the installed renderer")
    parser.add_argument("--staging-root", type=Path, help="Directory for the disposable test profile")
    args = parser.parse_args()
    dist = args.dist.resolve() if args.dist else None
    root = args.staging_root.resolve() if args.staging_root else None
    if root:
        root.mkdir(parents=True, exist_ok=True)
    os.chdir(SERVER)
    with tempfile.TemporaryDirectory(dir=root) as temp:
        os.environ["JIKIMAO_MEMORY_DIR"] = str(Path(temp) / "memory")
        os.environ["JIKIMAO_BG_TRANSCRIBE"] = "0"
        os.environ["JIKIMAO_INITIATIVE"] = "low"
        os.environ["JIKIMAO_WATCH_AUTO_CAST"] = "0"
        os.environ["JIKIMAO_WATCH_FACTS"] = "0"
        raise SystemExit(asyncio.run(run(dist, temp)))
