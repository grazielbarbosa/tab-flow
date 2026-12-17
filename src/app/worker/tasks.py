import re
from pathlib import Path
from types import SimpleNamespace

from celery.exceptions import MaxRetriesExceededError
from googleapiclient.errors import HttpError

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.errors import describe_error
from app.core.observability import (
    correlation,
    get_logger,
    record_failure,
    record_status,
    stage_timer,
)
from app.models.track import Track, TrackStatus
from app.core.paths import confined_path, validate_video_id
from app.services.audio_processor import RetryableAudioError
from app.worker.celery_app import celery_app

logger = get_logger("worker")

# Etapas de reprocessamento aceitas (issue #22; ver docs/fila-integracao.md).
FROM_STEPS = ("cifra", "audio", "publicacao")


def _is_cancelled(db, track: Track) -> bool:
    """Relê o status do banco: o cancelamento pode ter chegado via API
    enquanto uma etapa rodava. Nunca sobrescrever CANCELLED."""
    db.refresh(track)
    return track.status == TrackStatus.CANCELLED


def _mark_failed(db, track: Track, exc: Exception, *, after_retries: bool = False, stage_name: str = "cifra") -> bool:
    """Marca FAILED, salvo se a música foi cancelada no meio do caminho.

    Retorna True se marcou FAILED; False se preservou o CANCELLED.
    """
    db.rollback()  # descarta mudanças parciais da etapa que falhou
    if _is_cancelled(db, track):
        logger.info("track %s cancelada; erro ignorado: %s", track.id, exc)
        return False
    stage = track.status
    track.status = TrackStatus.FAILED
    public, detail = describe_error(exc, stage=stage)
    if after_retries:
        logger.error("track %s falhou após retries: %s", track.id, detail)
    else:
        logger.exception("track %s falhou: %s", track.id, detail)
    track.error_message = public
    db.commit()
    record_status(track.status)
    record_failure(stage_name)
    return True


def load_cached_result(track: Track) -> dict:
    """Reconstrói o ``result`` da publicação a partir dos artefatos em disco,
    sem rodar download/separação/transcrição de novo (from_step=publicacao).

    Espelha o layout de ``audio_processor.storage_paths`` sem importar o
    módulo (que puxa librosa/music21). A tablatura vem de
    ``track.tabs_text`` e as marcações automáticas de solo de
    ``track.solo_markers`` (ambas persistidas no pipeline).
    """
    # video_id do banco não é caminho confiável: valida e confina sob o
    # storage_root (mesma regra de audio_processor.storage_paths).
    root = Path(settings.storage_root)
    if track.video_id:
        validate_video_id(track.video_id)
        output_dir = confined_path(root, "output", track.video_id)
        midi_dir = confined_path(root, "midi", track.video_id)
        raw_path = confined_path(root, "raw", f"{track.video_id}.wav")
    else:
        output_dir = confined_path(root, "output")
        midi_dir = confined_path(root, "midi")
        raw_path = confined_path(root, "raw", "None.wav")
    mxl_paths = sorted(output_dir.glob("*.mxl")) if output_dir.exists() else []
    midi_paths = sorted(midi_dir.rglob("*.mid")) if midi_dir.exists() else []
    if track.youtube_url and not mxl_paths:
        logger.warning(
            "track %s: republicação sem MusicXML em cache (%s)",
            track.id,
            output_dir,
        )
    return {
        "raw": raw_path,
        "midi": midi_paths,
        "mxl": mxl_paths,
        "output": output_dir,
        "tabs": track.tabs_text or "",
        "solo_markers": getattr(track, "solo_markers", None) or [],
    }


@celery_app.task(bind=True, max_retries=5, name="app.worker.tasks.process_track_pipeline")
def process_track_pipeline(self, track_id: int, from_step: str = "cifra"):
    if from_step not in FROM_STEPS:
        raise ValueError(f"from_step inválido: {from_step!r} (use {', '.join(FROM_STEPS)})")

    # Correlação (#26): todo log desta execução carrega track_id/task_id.
    with correlation(track_id=track_id, task_id=self.request.id):
        return _run_pipeline(self, track_id, from_step)


def _run_pipeline(self, track_id: int, from_step: str):
    from app.services.audio_processor import process_audio
    from app.services.google_workspace import upload_results

    db = SessionLocal()
    track = db.get(Track, track_id)
    if not track:
        db.close()
        raise ValueError(f"Track {track_id} not found")

    # Etapa corrente p/ métrica de falha; download/separação/transcrição
    # moram dentro de process_audio — aqui a etapa é "audio".
    stage = "cifra"
    try:
        # Reentrega (task_acks_late) ou cancelamento antes de começar:
        # não executar nem sobrescrever o CANCELLED.
        if _is_cancelled(db, track):
            logger.info("track %s já cancelada; pipeline não executado", track.id)
            return
        track.current_attempt = self.request.retries + 1
        # Defensivo: cobre retry e reenfileiramento manual (o id é o mesmo
        # entre tentativas do Celery).
        if self.request.id:
            track.celery_task_id = self.request.id
        db.commit()
        logger.info(
            "processamento iniciado",
            extra={"attempt": track.current_attempt, "from_step": from_step,
                   "status": track.status.value},
        )

        # Cifra: "cifra" refaz (a API limpou as seções); "audio" mantém as
        # seções e só busca se ainda não houver; "publicacao" não busca —
        # publica o que já está persistido.
        if (
            from_step in ("cifra", "audio")
            and (track.cifra_url or track.cifra_text)
            and not track.cifra_sections
        ):
            with stage_timer("cifra"):
                process_cifra(track, db)
            if _is_cancelled(db, track):
                logger.info("track %s cancelada após a cifra", track.id)
                return

        if _is_cancelled(db, track):
            logger.info("track %s cancelada antes do áudio/publicação", track.id)
            return
        if track.youtube_url:
            if from_step == "publicacao":
                stage = "publicacao"
                result = load_cached_result(track)
            else:
                # Cache de arquivo pula download/separação já feitos;
                # a transcrição roda de novo.
                stage = "audio"
                with stage_timer("audio"):
                    result = process_audio(track, db)
            if _is_cancelled(db, track):
                logger.info("track %s cancelada antes da publicação", track.id)
                return
            stage = "publicacao"
            with stage_timer("publicacao"):
                upload_results(track, result, db)
        elif track.cifra_url or track.cifra_text:
            # Só cifra (URL ou texto colado): Doc estruturado sem áudio/tabs.
            stage = "publicacao"
            with stage_timer("publicacao"):
                upload_results(track, {}, db)

        if _is_cancelled(db, track):
            # Cancelou durante a publicação: o Doc pode já ter sido criado
            # (efeito externo não desfaz), mas o status fica CANCELLED.
            logger.info("track %s cancelada durante a publicação", track.id)
            return
        track.status = TrackStatus.COMPLETED
        track.error_message = None
        db.commit()
        record_status(track.status)
        logger.info("processamento concluído")
    except (RetryableAudioError, HttpError) as exc:
        db.rollback()
        if _is_cancelled(db, track):
            logger.info("track %s cancelada; sem retry: %s", track.id, exc)
            return
        logger.warning(
            "falha temporária, reagendando retry",
            extra={"stage": stage, "attempt": self.request.retries + 1},
        )
        try:
            raise self.retry(exc=exc, countdown=2 ** self.request.retries)
        except MaxRetriesExceededError:
            if _mark_failed(db, track, exc, after_retries=True, stage_name=stage):
                raise
    except Exception as exc:
        if _mark_failed(db, track, exc, stage_name=stage):
            raise
    finally:
        db.close()


_TOM_LINE = re.compile(r"^\s*Tom:\s*([A-G](?:#|b)?m?)\s*$")
_CHORD_TOKEN = re.compile(r"\S+")


def _manual_cifra(track: Track):
    """Monta o equivalente ao retorno do scraper a partir do texto colado.

    Sem fetch (#27): corpo é o próprio texto; artista/título/tom vêm dos
    campos da criação. Uma linha ``Tom: C`` no início (comum ao copiar do
    Cifra Club) é aproveitada como tom original quando ele não foi
    informado e sai do corpo. Os acordes são extraídos das linhas de
    acordes com posição, no mesmo formato do scraper, para diagramas e
    negrito funcionarem igual.
    """
    from app.services.transposition import is_chord_line, parse_chord

    lines = track.cifra_text.split("\n")
    key = track.musical_key
    for index, line in enumerate(lines[:5]):
        match = _TOM_LINE.match(line)
        if match:
            key = key or match.group(1)
            lines[index] = ""
            break
    body = "\n".join(lines).strip("\n")
    chords = []
    for line_number, line in enumerate(body.split("\n")):
        if not is_chord_line(line):
            continue
        for token in _CHORD_TOKEN.finditer(line):
            clean = token.group().strip("(),")
            if parse_chord(clean):
                start = token.start() + token.group().index(clean)
                chords.append(
                    SimpleNamespace(
                        line=line_number,
                        start=start,
                        end=start + len(clean),
                        chord=clean,
                    )
                )
    return SimpleNamespace(
        artist=track.artist,
        title=track.title,
        key=key,
        body=body,
        chords=tuple(chords),
    )


def process_cifra(track: Track, db) -> None:
    """Estrutura a cifra, deduplica as seções e persiste no registro.

    Fonte: texto colado (``cifra_text``, sem scraping) ou download da
    ``cifra_url``. Daí em diante é o mesmo caminho — parser, dedup e
    transposição para o tom de execução.
    """
    from app.services.cifra_parser import parse_cifra_body

    if track.cifra_text:
        cifra = _manual_cifra(track)
    else:
        from app.services.cifra_scraper import fetch_cifra

        cifra = fetch_cifra(track.cifra_url)
    parsed = parse_cifra_body(cifra.body)
    # Tom de execução: transpõe as seções e sugere capotraste.
    transposed_sections = None
    if track.execution_key and cifra.key and track.execution_key != cifra.key:
        from app.services.transposition import (
            semitones_between,
            suggest_capo,
            transpose_sections,
        )

        semitones = semitones_between(cifra.key, track.execution_key)
        if semitones:
            transposed_sections = transpose_sections(
                _sections_payload(parsed, cifra), semitones, track.execution_key
            )
            suggestions = suggest_capo(cifra.key, track.execution_key)
            track.capo = suggestions[0].capo if suggestions else None
    track.artist = track.artist or cifra.artist
    track.title = track.title or cifra.title
    track.musical_key = cifra.key or track.musical_key
    track.cifra_sections = transposed_sections or _sections_payload(parsed, cifra)
    db.commit()


def _sections_payload(parsed, cifra) -> dict:
    return {
        "sections": [
            {
                "name": section.name,
                "occurrences": section.occurrences,
                "lines": [
                    {"text": line.text, "backing_vocal": line.backing_vocal}
                    for line in section.lines
                ],
            }
            for section in parsed.sections
        ],
        "sequence": [
            {
                "name": item.name,
                "section_index": item.section_index,
                "is_repeat": item.is_repeat,
            }
            for item in parsed.sequence
        ],
        "chords": [
            {"line": c.line, "start": c.start, "end": c.end, "chord": c.chord}
            for c in cifra.chords
        ],
    }


@celery_app.task(bind=True, max_retries=5, name="app.worker.tasks.regenerate_doc")
def regenerate_doc(self, track_id: int):
    """Regenera o Doc após edição manual das seções (issue #18).

    Disparada pelo PUT /api/tracks/{id}/sections quando
    ``mark_doc_for_regeneration`` está ligado. Não baixa cifra nem
    reprocessa áudio: ``upload_results(track, {}, db)`` substitui o
    conteúdo do Doc existente (flag ``doc_regeneration_pending``, ver
    google_workspace) ou cria o Doc se ainda não houver. A seção
    [Tablatura] vem de ``track.tabs_text`` e o [Solo] automático de
    ``track.solo_markers`` (persistidos no pipeline).
    """
    with correlation(track_id=track_id, task_id=self.request.id):
        return _run_regenerate_doc(self, track_id)


def _run_regenerate_doc(self, track_id: int):
    from app.services.google_workspace import upload_results

    db = SessionLocal()
    track = db.get(Track, track_id)
    if not track:
        db.close()
        raise ValueError(f"Track {track_id} not found")
    try:
        if _is_cancelled(db, track):
            logger.info("track %s cancelada; Doc não regenerado", track.id)
            return
        if self.request.id:
            track.celery_task_id = self.request.id
            db.commit()
        logger.info("regeneração do Doc iniciada")
        with stage_timer("publicacao"):
            # Marca UPLOADING e substitui o conteúdo do Doc (ou cria).
            upload_results(track, {}, db)
        if _is_cancelled(db, track):
            # Cancelou durante a publicação: o Doc pode já ter sido
            # atualizado (efeito externo não desfaz), mas o status
            # permanece CANCELLED.
            logger.info("track %s cancelada durante a regeneração", track.id)
            return
        # upload_results deixa UPLOADING; restaurar o estado terminal.
        track.status = TrackStatus.COMPLETED
        track.error_message = None
        db.commit()
        record_status(track.status)
        logger.info("Doc regenerado")
    except HttpError as exc:
        db.rollback()
        if _is_cancelled(db, track):
            logger.info("track %s cancelada; sem retry: %s", track.id, exc)
            return
        logger.warning(
            "falha temporária ao regenerar o Doc, reagendando retry",
            extra={"stage": "publicacao", "attempt": self.request.retries + 1},
        )
        try:
            raise self.retry(exc=exc, countdown=2 ** self.request.retries)
        except MaxRetriesExceededError:
            if _mark_failed(db, track, exc, after_retries=True, stage_name="publicacao"):
                raise
    except Exception as exc:
        if _mark_failed(db, track, exc, stage_name="publicacao"):
            raise
    finally:
        db.close()
