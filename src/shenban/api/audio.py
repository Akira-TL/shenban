from shenban.preparation import PreparedAudio, prepare_audio

MAX_UPLOAD_BYTES = 1_100_000


def validate_audio(payload: bytes) -> PreparedAudio:
    if len(payload) > MAX_UPLOAD_BYTES:
        raise ValueError("录音文件过大，请选择不超过30秒的短录音")
    audio = prepare_audio(payload)
    if audio.sample_rate != 16000 or audio.original_channels != 1:
        raise ValueError("请选择16 kHz、单声道、16位PCM格式的WAV录音")
    if len(audio.signal) > 480000:
        raise ValueError("录音超过30秒，请选择一段短录音")
    return audio
