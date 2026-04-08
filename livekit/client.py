#!/usr/bin/env python3
"""MIRA Voice Client - Microphone and speaker support"""

import asyncio
import logging
from datetime import datetime
import requests
import numpy as np
import sounddevice as sd
from livekit import rtc
from queue import Queue
import threading

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

TOKEN_SERVER_URL = "http://localhost:8000/get-token"
SAMPLE_RATE = 24000
CHANNELS = 1
FRAME_SIZE = 480


class MiraVoiceClient:
    def __init__(self):
        self.room = None
        self.audio_source = None
        self.speaker_queue = Queue()
        self.running = False
        self.room_name = f"mira-voice-{datetime.now().strftime('%Y%m%d-%H%M%S')}"

    def get_token(self):
        try:
            response = requests.get(TOKEN_SERVER_URL.replace("/get-token", "/"))
            if response.status_code != 200:
                logger.error("Token server not running")
                return None
        except:
            logger.error("Cannot connect to token server")
            return None

        response = requests.post(
            TOKEN_SERVER_URL,
            json={
                "room_name": self.room_name,
                "participant_identity": "voice-user",
                "participant_name": "Voice User",
            },
        )
        data = response.json()
        logger.info(f"Got token for room: {self.room_name}")
        return data

    def speaker_thread(self):
        logger.info("Speaker thread started")
        with sd.OutputStream(
            samplerate=SAMPLE_RATE, channels=CHANNELS, dtype=np.int16
        ) as stream:
            while self.running:
                try:
                    audio_data = self.speaker_queue.get(timeout=0.1)
                    if audio_data is not None:
                        stream.write(audio_data)
                except:
                    continue
        logger.info("Speaker thread stopped")

    async def publish_microphone(self):
        logger.info("Starting microphone...")
        self.audio_source = rtc.AudioSource(SAMPLE_RATE, CHANNELS)
        track = rtc.LocalAudioTrack.create_audio_track("microphone", self.audio_source)
        options = rtc.TrackPublishOptions()
        options.source = rtc.TrackSource.SOURCE_MICROPHONE
        await self.room.local_participant.publish_track(track, options)
        logger.info("Microphone published")

        def audio_callback(indata, frames, time_info, status):
            audio_int16 = (indata.copy() * 32767).astype(np.int16)
            audio_frame = rtc.AudioFrame(
                data=audio_int16.tobytes(),
                sample_rate=SAMPLE_RATE,
                num_channels=CHANNELS,
                samples_per_channel=frames,
            )
            asyncio.run_coroutine_threadsafe(
                self.audio_source.capture_frame(audio_frame), asyncio.get_event_loop()
            )

        with sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype=np.float32,
            blocksize=FRAME_SIZE,
            callback=audio_callback,
        ):
            logger.info("Microphone active - speak now!")
            while self.running:
                await asyncio.sleep(0.1)

    async def handle_track_subscribed(self, track, publication, participant):
        logger.info(f"Subscribed to {track.kind} from {participant.identity}")
        if track.kind == rtc.TrackKind.KIND_AUDIO:
            audio_stream = rtc.AudioStream(track)
            logger.info("Receiving audio from MIRA...")
            async for audio_frame_event in audio_stream:
                frame = audio_frame_event.frame
                audio_data = np.frombuffer(frame.data, dtype=np.int16)
                self.speaker_queue.put(audio_data)

    async def run(self):
        token_data = self.get_token()
        if not token_data:
            return

        self.room = rtc.Room()
        self.running = True

        @self.room.on("participant_connected")
        def on_participant_connected(participant):
            logger.info(f"Participant joined: {participant.identity}")

        @self.room.on("track_subscribed")
        def on_track_subscribed(track, publication, participant):
            asyncio.create_task(
                self.handle_track_subscribed(track, publication, participant)
            )

        try:
            logger.info("Connecting to LiveKit...")
            await self.room.connect(token_data["url"], token_data["token"])
            logger.info("Connected! Waiting for agent...")

            speaker_thread_obj = threading.Thread(
                target=self.speaker_thread, daemon=True
            )
            speaker_thread_obj.start()
            await asyncio.sleep(2)
            await self.publish_microphone()
        except KeyboardInterrupt:
            logger.info("Shutting down...")
        finally:
            self.running = False
            await self.room.disconnect()


async def main():
    print("\n" + "=" * 70)
    print("  MIRA Voice Client")
    print("=" * 70)
    print("\n- Speak into microphone to talk to MIRA")
    print("- Press Ctrl+C to exit\n")
    client = MiraVoiceClient()
    await client.run()


if __name__ == "__main__":
    asyncio.run(main())
