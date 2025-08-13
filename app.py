# app.py
import streamlit as st
import requests
from requests.auth import HTTPBasicAuth
import time
import pandas as pd
from collections import Counter

# ====== CONFIG ======
jenkins_url = st.secrets["JENKINS_URL"]
username = st.secrets["USERNAME"]
api_token = st.secrets["API_TOKEN"]

# List of all your Jenkins jobs
JENKINS_JOBS = st.secrets["JENKINS"]["jobs"]

DATABASE_TYPES = [
    "SLAVE", "SLAVE_PIPE_SEPARATED_EXECUTION", "ALLSLAVE", "MASTER_DB_SCHEMA",
    "LOYALTY_SCHEMA", "PROPERTY_INTERFACES_INTERFACES_SCHEMA",
    "THIRDPARTY_SCHEMA", "TRAINKEY_SCHEMA", "HK_IHG_CUSTOM"
]

# ====== HELPER FUNCTIONS ======
def trigger_jenkins_job(job_name, params):
    build_url = f"{jenkins_url}/job/{job_name}/buildWithParameters"
    response = requests.post(build_url, auth=HTTPBasicAuth(username, api_token), params=params)
    if response.status_code not in [200, 201]:
        st.error(f"❌ Failed to trigger job: {response.status_code} {response.text}")
        return None
    queue_url = response.headers.get('Location')
    if queue_url.startswith("http://"):
        queue_url = queue_url.replace("http://", "https://")
    return queue_url

def get_build_number(queue_url):
    while True:
        r = requests.get(f"{queue_url}api/json", auth=HTTPBasicAuth(username, api_token))
        data = r.json()
        if 'executable' in data:
            return data['executable']['number']
        time.sleep(2)

def wait_for_build(job_name, build_number):
    with st.spinner(f"⏳ Waiting for build #{build_number} to finish..."):
        while True:
            r = requests.get(f"{jenkins_url}/job/{job_name}/{build_number}/api/json",
                             auth=HTTPBasicAuth(username, api_token))
            data = r.json()
            if not data['building']:
                # st.success(f"✅ Build #{build_number} completed with result: {data['result']}")
                st.success(f"✅ Build #{build_number} completed")
                return data['result']
            time.sleep(2)

def get_first_artifact_relative_path(job_name, build_number):
    url = f"{jenkins_url}/job/{job_name}/{build_number}/api/json"
    r = requests.get(url, auth=HTTPBasicAuth(username, api_token))
    data = r.json()
    artifacts = data.get('artifacts', [])
    if not artifacts:
        st.warning(f"❌ No artifacts found for build #{build_number}")
        return None
    return artifacts[0]['relativePath']

def download_artifact_text(job_name, build_number, artifact_relative_path):
    artifact_url = f"{jenkins_url}/job/{job_name}/{build_number}/artifact/{artifact_relative_path}"
    r = requests.get(artifact_url, auth=HTTPBasicAuth(username, api_token))
    if r.status_code == 200:
        return r.text
    else:
        st.warning(f"❌ Failed to download artifact: {r.status_code}. URL: {artifact_url}")
        return None

# ====== PARSE JENKINS OUTPUT ======
def parse_jenkins_output(raw_text, is_file=False):
    if is_file:
        with open(raw_text, 'r') as f:
            raw_text = f.read()

    lines = raw_text.splitlines()
    data_lines = [l.rstrip() for l in lines if "|" in l and not l.startswith("+")]
    if len(data_lines) < 2:
        return pd.DataFrame()

    # Header
    header_line = data_lines[0]
    columns = [c.strip() for c in header_line.split("|") if c.strip()]

    # Fix duplicate column names
    counts = Counter()
    new_cols = []
    for col in columns:
        if counts[col]:
            new_cols.append(f"{col}_{counts[col]}")
        else:
            new_cols.append(col)
        counts[col] += 1
    columns = new_cols

    data = []
    current_row = []
    num_cols = len(columns)

    for line in data_lines[1:]:
        row_values = [v.strip() for v in line.split("|")]
        if row_values[0] == "":
            row_values = row_values[1:]
        if row_values and row_values[-1] == "":
            row_values = row_values[:-1]

        if not current_row:
            current_row = row_values
        else:
            if len(row_values) >= num_cols / 2:
                data.append(current_row)
                current_row = row_values
            else:
                current_row[-1] += "\n" + " | ".join(row_values)

    if current_row:
        data.append(current_row)

    # Normalize row lengths
    for i, row in enumerate(data):
        if len(row) < num_cols:
            row += [""] * (num_cols - len(row))
        elif len(row) > num_cols:
            row = row[:num_cols-1] + ["|".join(row[num_cols-1:])]
            data[i] = row

    df = pd.DataFrame(data, columns=columns)
    df = df.loc[:, df.columns != '']
    df.reset_index(drop=True, inplace=True)
    return df

# ====== STREAMLIT UI ======
st.set_page_config(page_title="Jenkins SQL Executor", layout="wide")
st.title("🚀 Jenkins SQL Query Executor")

# Tabs for query vs history (future)
tab1, tab2 = st.tabs(["Run Query", "History"])

with tab1:
    col1, col2 = st.columns([3, 1])

    with col1:
        database_type = st.selectbox("Select Database Type", DATABASE_TYPES)
        sql_query = st.text_area("Enter SQL Query", height=150)

        if database_type == "SLAVE_PIPE_SEPARATED_EXECUTION":
            properties_input = st.text_input("Enter comma-separated properties")
            selected_properties = [p.strip() for p in properties_input.split(",") if p.strip()]
        else:
            property_code = st.text_input("Property Code")

    with col2:
        job_name = st.selectbox("Select Jenkins Job", JENKINS_JOBS)
        st.markdown("### ⚙️ Job Info")
        st.metric("Selected Job", job_name)
        st.metric("Database Type", database_type)

    if st.button("Run Query"):
        with st.spinner("⏳ Triggering Jenkins Job..."):
            params = {"Database_Type": database_type, "Select_Query": sql_query, "PIPE_SEPARATED": "false"}

            if database_type == "SLAVE_PIPE_SEPARATED_EXECUTION" and selected_properties:
                for prop in selected_properties:
                    st.info(f"Running for property: {prop}")
                    params["Property_Code"] = prop
                    queue_url = trigger_jenkins_job(job_name, params)
                    if queue_url:
                        build_number = get_build_number(queue_url)
                        wait_for_build(job_name, build_number)
                        artifact_rel_path = get_first_artifact_relative_path(job_name, build_number)
                        if artifact_rel_path:
                            artifact_text = download_artifact_text(job_name, build_number, artifact_rel_path)
                            df = parse_jenkins_output(artifact_text)
                            with st.expander(f"Results for {prop}"):
                                if not df.empty:
                                    st.dataframe(df)
                                    csv = df.to_csv(index=False)
                                    st.download_button(f"Download CSV for {prop}", data=csv, file_name=f"{prop}_results.csv")
                                else:
                                    st.text_area("Raw Output", value=artifact_text, height=300)
            else:
                params["Property_Code"] = property_code
                queue_url = trigger_jenkins_job(job_name, params)
                if queue_url:
                    build_number = get_build_number(queue_url)
                    wait_for_build(job_name, build_number)
                    artifact_rel_path = get_first_artifact_relative_path(job_name, build_number)
                    if artifact_rel_path:
                        artifact_text = download_artifact_text(job_name, build_number, artifact_rel_path)
                        df = parse_jenkins_output(artifact_text)
                        with st.expander("Results"):
                            if not df.empty:
                                st.dataframe(df)
                                csv = df.to_csv(index=False)
                                st.download_button("Download CSV", data=csv, file_name="results.csv")
                            else:
                                st.text_area("Raw Output", value=artifact_text, height=400)
