"""First milestone: a real UI shell; no simulated search or planning outputs."""
import os
from pathlib import Path
import httpx
import streamlit as st
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / '.env')
st.set_page_config(page_title='AI Event City Explorer', page_icon='🗽')
st.title('AI Event City Explorer')
st.write('Plan one day of ticketed events in New York.')
st.info('Project setup milestone. Live event search and itinerary generation will be added next.')
with st.form('preferences'):
    st.text_input('City', value='New York', disabled=True)
    st.date_input('Travel date')
    st.text_area('What would you like to do?', placeholder='Live music in the evening, with a relaxed schedule.')
    a,b = st.columns(2)
    a.time_input('Available from')
    b.time_input('Available until')
    st.number_input('Ticket budget (USD per person)', min_value=0, value=100)
    st.form_submit_button('Planning coming next', disabled=True)
st.caption('Local timezone: America/New_York. No events or recommendations are fabricated.')
if st.button('Check backend connection'):
    try:
        with httpx.Client(timeout=5) as client:
            response=client.get(os.getenv('API_BASE_URL','http://127.0.0.1:8000')+'/health')
            response.raise_for_status()
        st.success('Backend is running.')
        st.json(response.json())
    except (httpx.HTTPError, ValueError):
        st.error('Backend unavailable. Start FastAPI using the README instructions.')
