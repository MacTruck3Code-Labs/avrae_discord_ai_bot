"""Non-mutating integration assertions from inside the headless test container."""

import os
import urllib.request

from pymongo import MongoClient
from pymongo.errors import OperationFailure
import redis

from scripts.selfhost.bootstrap import configure, FIXTURE


def verify():
    configure()
    with urllib.request.urlopen("http://127.0.0.1:8080/ready", timeout=5) as response:
        assert response.status == 200 and response.read() == b"ready"
    with MongoClient(os.environ["MONGO_URL"], serverSelectionTimeoutMS=5000) as mongo:
        assert mongo.avrae.static_data.count_documents({"key": "books"}) == 1
        assert mongo.avrae.static_data.find_one({"key": "books"})["object"] == FIXTURE["object"]
        assert mongo.avrae.selfhost_health.find_one({"_id": "readiness"})["ok"]
        assert mongo.avrae.dm_schema.find_one({"_id": "managed"})["version"] == 1
        assert mongo.avrae.selfhost_health.find_one({"_id": "managed"})["transactions"]
        try:
            mongo.admin.command("usersInfo")
        except OperationFailure as exc:
            assert exc.code == 13
        else:
            raise AssertionError("Application identity has admin privilege")
    with MongoClient("mongodb://mongo:27017/avrae?replicaSet=avrae-rs", serverSelectionTimeoutMS=5000) as anonymous:
        try:
            anonymous.avrae.static_data.find_one()
        except OperationFailure as exc:
            assert exc.code == 13
        else:
            raise AssertionError("Anonymous Mongo access was allowed")
    with redis.Redis(host="redis", port=6379, socket_timeout=3) as client:
        try:
            client.get("selfhost:readiness")
        except redis.exceptions.AuthenticationError:
            pass
        else:
            raise AssertionError("Anonymous Redis access was allowed")
    print("PASS: headless readiness, unique persistent synthetic fixture, scoped Mongo role and anonymous denial")


if __name__ == "__main__":
    verify()
