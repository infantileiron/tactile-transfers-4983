"""巡检观察与交班单。

每个巡检分钟（时段）对同一目的地的两条导引线路——触觉线 ``tactile`` 与
无台阶线 ``step-free``——各做一次观察。同一分钟同一线路的重复提问只保留
首次答复，不会重复增加时段数。指标只统计使用“巡检”账号留下的带观察记录的
查询；每条答复跟随它实际写入路线结果时的发布版本（generation）。

交班单是签发时刻的不可变快照：之后到达的答复只进入当版最新记录，不回写
旧单；回看旧版仍能查到当时还缺的导引要求。
"""

from uuid import uuid4

from app import releases
from app.access import INSPECTION_ACTOR
from app.errors import BusinessError, Conflict, Missing
from app.jsoncodec import dump, integer, load, object_value, text

# 同一分钟要查齐的两条导引线路。
GUIDES = ("tactile", "step-free")


def _payload(body):
    return object_value(body, "observation payload")


def _observation_input(body):
    payload = _payload(body)
    unknown = set(payload) - {"minute", "destination", "guide", "available", "generation"}
    if unknown:
        raise BusinessError("Observation has unknown fields")
    minute = integer(payload.get("minute"), "minute")
    destination = text(payload.get("destination"), "destination", 80)
    guide = text(payload.get("guide"), "guide", 40)
    if guide not in GUIDES:
        raise BusinessError("guide must be one of tactile or step-free")
    available = payload.get("available")
    if type(available) is not bool:
        raise BusinessError("available must be boolean")
    return minute, destination, guide, available, payload.get("generation")


def record_observation(db, actor, body):
    """登记一条巡检查询答复；同一分钟同一线路重试不重复计数。"""
    minute, destination, guide, available, requested = _observation_input(body)
    current = releases.active(db)
    if current is None:
        raise Missing("Publish a catalog before recording inspections")
    # 答复跟着实际出路线结果的版本走：显式版本仅用于并发核对，不改变归属。
    if requested is not None:
        integer(requested, "generation", 1)
        if requested != current["generation"]:
            raise Conflict("Route result changed during inspection",
                           details={"generation": current["generation"]})
    generation = current["generation"]
    # 同一分钟、同一目的地、同一线路只保留首次答复，重试幂等。
    # INSERT OR IGNORE 同时兜住并发竞态：两个相同观察只有一个能写入，
    # 落败方（rowcount=0）回查后返回已落库的首次答复，而不是抛出唯一约束错误。
    inserted = db.execute(
        "INSERT OR IGNORE INTO inspection_observations(actor,minute,destination,guide,available,generation) "
        "VALUES (?,?,?,?,?,?)",
        (actor, minute, destination, guide, int(available), generation),
    ).rowcount == 1
    stored = db.execute(
        "SELECT id,available,generation FROM inspection_observations "
        "WHERE minute=? AND destination=? AND guide=?",
        (minute, destination, guide),
    ).fetchone()
    return {"minute": minute, "destination": destination, "guide": guide,
            "available": bool(stored["available"]), "generation": stored["generation"],
            "duplicate": not inserted, "observation_id": stored["id"]}


def _rows(db, generation):
    """取某发布版（或当版最新）下巡检账号留下的观察。"""
    if generation is None:
        return db.execute(
            "SELECT minute,destination,guide,available FROM inspection_observations "
            "WHERE actor=? ORDER BY minute,destination,guide",
            (INSPECTION_ACTOR,),
        ).fetchall()
    return db.execute(
        "SELECT minute,destination,guide,available FROM inspection_observations "
        "WHERE generation=? AND actor=? ORDER BY minute,destination,guide",
        (generation, INSPECTION_ACTOR),
    ).fetchall()


def summarize(db, generation=None):
    """按“分钟 + 目的地”聚合，重试不重复增加时段数。

    查齐时段数：两条线路都已有答复的分钟数。
    全空百分比：查齐时段里两条线路都没路的百分数。
    待查：逐个列出分钟、目的地和还欠的线路。
    """
    slots = {}
    for row in _rows(db, generation):
        slot = slots.setdefault((row["minute"], row["destination"]), {})
        slot[row["guide"]] = bool(row["available"])
    complete = []
    pending = []
    for (minute, destination), answers in sorted(slots.items()):
        missing = [guide for guide in GUIDES if guide not in answers]
        if missing:
            pending.append({"minute": minute, "destination": destination, "missing": missing})
        else:
            complete.append((minute, destination, answers))
    fully_empty = sum(
        1 for _, _, answers in complete
        if not answers["tactile"] and not answers["step-free"]
    )
    checked = len(complete)
    percentage = round(100.0 * fully_empty / checked, 6) if checked else None
    return {"checked_periods": checked, "fully_empty_percentage": percentage,
            "fully_empty_periods": fully_empty, "pending": pending}


def issue_handover(db, actor, body):
    """签发一张不可变交班单，返回单号。"""
    payload = _payload(body)
    unknown = set(payload) - {"deadline", "generation"}
    if unknown:
        raise BusinessError("Handover has unknown fields")
    deadline = text(payload.get("deadline"), "deadline", 60)
    current = releases.active(db)
    if current is None:
        raise Missing("Publish a catalog before issuing a handover")
    generation = current["generation"]
    if payload.get("generation") is not None and integer(payload.get("generation"), "generation", 1) != generation:
        raise Conflict("Route result changed during handover", details={"generation": generation})
    snapshot = summarize(db, generation)
    handover_id = "HO-" + uuid4().hex
    document = {"handover_id": handover_id, "issued_by": actor, "deadline": deadline,
                "generation": generation, **snapshot}
    db.execute("INSERT INTO handovers(handover_id,actor,deadline,generation,body) VALUES (?,?,?,?,?)",
               (handover_id, actor, deadline, generation, dump(document)))
    return document


def get_handover(db, handover_id):
    """取回原单：已交到手上的单子再看，仍是签发时的数字。"""
    key = text(handover_id, "handover_id", 80)
    row = db.execute("SELECT body FROM handovers WHERE handover_id=?", (key,)).fetchone()
    if row is None:
        raise Missing("Handover does not exist")
    return load(row["body"])


def latest(db, generation=None):
    """当版最新记录（或指定旧版的当时记录），沿用交班单的三个栏目。"""
    if generation is not None:
        integer(generation, "generation", 1)
        releases.get_release(db, generation)
    current = releases.active(db)
    return {"generation": generation if generation is not None else (current["generation"] if current else 0),
            **summarize(db, generation)}
