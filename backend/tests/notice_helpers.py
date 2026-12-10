import time


def run_job(client, kind, day, wait=10.0):
    started = client.post(f"/api/notices/{kind}/jobs?day={day}")
    assert started.status_code == 200
    job_id = started.json()["job_id"]
    end = time.time() + wait
    while time.time() < end:
        job = client.get(f"/api/notices/jobs/{job_id}").json()
        if job["status"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("the notice job did not finish")
