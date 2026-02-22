import streamlit as st
import pandas as pd
import numpy as np
import plotly.express as px
import plotly.graph_objects as go
from ortools.sat.python import cp_model

# ==========================================
# PAGE CONFIGURATION
# ==========================================
st.set_page_config(layout="wide", page_title="IIM Ranchi Timetable Optimizer", page_icon="📅")

# ==========================================
# 1. SIDEBAR: INDEPENDENT VARIABLES
# ==========================================
st.sidebar.image("https://upload.wikimedia.org/wikipedia/en/thumb/f/f6/Indian_Institute_of_Management_Ranchi_Logo.svg/1200px-Indian_Institute_of_Management_Ranchi_Logo.svg.png", width=150)
st.sidebar.header("⚙️ Scheduling Parameters")

max_capacity = st.sidebar.slider("Max Students per Section", 40, 100, 70, help="Courses with more students will be split into Section A & B.")
initial_rooms = st.sidebar.number_input("Initial Classrooms (Weeks 1-4)", min_value=1, max_value=20, value=10)
reduced_rooms = st.sidebar.number_input("Reduced Classrooms (Weeks 5-10)", min_value=1, max_value=20, value=4)
reduction_week = st.sidebar.slider("Week of Capacity Reduction", 1, 10, 5)
max_daily_sessions_student = st.sidebar.slider("Max Daily Sessions per Section", 1, 5, 2, help="To prevent student burnout, limits the max sessions a single section can have in a day.")

st.sidebar.markdown("---")
st.sidebar.markdown("**Hard Constraints Enforced:**\n- 20 Sessions per course section\n- Zero faculty overlapping\n- Strict classroom capacity limits per week\n- Reduced Sunday timings")

# ==========================================
# 2. DATA PROCESSING (MOCK DATA GENERATOR)
# ==========================================
@st.cache_data
def load_and_process_data(max_cap):
    # Simulated aggregated data based on WAI_Data.xlsx
    courses = [
        {"Course": "Fixed Income Sec.", "Faculty": "Prof. Prasenjit", "Students": 81},
        {"Course": "Investment Mgmt.", "Faculty": "Prof. Anand", "Students": 75},
        {"Course": "Business Valuation", "Faculty": "Prof. Anand", "Students": 50},
        {"Course": "Derivatives", "Faculty": "Prof. Kamran", "Students": 60},
        {"Course": "Data Mining", "Faculty": "Prof. Pradip", "Students": 64},
        {"Course": "Digital Transformation", "Faculty": "Prof. Arindam", "Students": 80},
        {"Course": "Consumer Behavior", "Faculty": "Prof. Jyotsna", "Students": 79},
        {"Course": "Supply Chain Mgmt.", "Faculty": "Prof. Pritee", "Students": 49},
    ]
    
    df = pd.DataFrame(courses)
    df['Sections'] = np.where(df['Students'] > max_cap, 2, 1)
    df['Total_Sessions_Required'] = df['Sections'] * 20
    
    # Expand to individual sections
    sections_list = []
    for _, row in df.iterrows():
        for sec in range(row['Sections']):
            sec_name = "Sec A" if sec == 0 else "Sec B"
            sections_list.append({
                "Course": row['Course'],
                "Section": sec_name if row['Sections'] > 1 else "Core",
                "Faculty": row['Faculty'],
                "Students": int(row['Students'] / row['Sections'])
            })
            
    return df, pd.DataFrame(sections_list)

course_data, sections_data = load_and_process_data(max_capacity)

# ==========================================
# 3. OPERATIONS RESEARCH MODEL (OR-TOOLS)
# ==========================================
@st.cache_data
def solve_timetable(sections_df, init_rooms, red_rooms, red_week, max_daily):
    model = cp_model.CpModel()
    
    num_weeks = 10
    num_days = 7  # 0: Mon, ..., 6: Sun
    num_slots = 5 # 1.5 hr slots (e.g., 9:00, 10:45, 13:15, 15:00, 16:45)
    
    num_sections = len(sections_df)
    
    # x[c, w, d, s] = 1 if section 'c' is scheduled in week 'w', day 'd', slot 's'
    x = {}
    for c in range(num_sections):
        for w in range(num_weeks):
            for d in range(num_days):
                for s in range(num_slots):
                    x[c, w, d, s] = model.NewBoolVar(f'x_{c}_{w}_{d}_{s}')
                    
    # Constraint 1: Exactly 20 sessions per section
    for c in range(num_sections):
        model.Add(sum(x[c, w, d, s] for w in range(num_weeks) for d in range(num_days) for s in range(num_slots)) == 20)
        
    # Constraint 2: Dynamic Classroom Capacity Limit per slot
    for w in range(num_weeks):
        # Room limits based on the week
        current_capacity = init_rooms if (w + 1) < red_week else red_rooms
        for d in range(num_days):
            for s in range(num_slots):
                model.Add(sum(x[c, w, d, s] for c in range(num_sections)) <= current_capacity)
                
    # Constraint 3: Faculty Overlap (Faculty cannot teach two sections at the same time)
    faculty_groups = sections_df.groupby('Faculty').groups
    for faculty, indices in faculty_groups.items():
        for w in range(num_weeks):
            for d in range(num_days):
                for s in range(num_slots):
                    model.Add(sum(x[c, w, d, s] for c in indices) <= 1)
                    
    # Constraint 4: Max Daily Sessions per Student (Section) to prevent burnout
    for c in range(num_sections):
        for w in range(num_weeks):
            for d in range(num_days):
                model.Add(sum(x[c, w, d, s] for s in range(num_slots)) <= max_daily)
                
    # Constraint 5: Sunday specific timings (Sundays until 5:00 PM -> Block Slot 4 & 5)
    for c in range(num_sections):
        for w in range(num_weeks):
            model.Add(x[c, w, 6, 3] == 0) # Slot 4 (Afternoon)
            model.Add(x[c_id:=c, w, 6, 4] == 0) # Slot 5 (Evening)
            
    # Soft Objective: Minimize classes on weekends (Days 5 & 6)
    weekend_penalty = sum(x[c, w, d, s] for c in range(num_sections) for w in range(num_weeks) for d in [5, 6] for s in range(num_slots))
    model.Minimize(weekend_penalty)
    
    # Solve the model
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 15.0 # Timeout to ensure Streamlit remains responsive
    
    with st.spinner("🤖 OR-Tools Solver is optimizing the schedule..."):
        status = solver.Solve(model)
        
    schedule = []
    unscheduled = 0
    
    if status == cp_model.OPTIMAL or status == cp_model.FEASIBLE:
        # Reconstruct Schedule & Assign specific Classrooms
        for w in range(num_weeks):
            for d in range(num_days):
                for s in range(num_slots):
                    # Find all sections scheduled in this exact slot
                    active_sections = [c for c in range(num_sections) if solver.Value(x[c, w, d, s]) == 1]
                    
                    # Greedily assign a classroom to each active section
                    for i, c in enumerate(active_sections):
                        row = sections_df.iloc[c]
                        schedule.append({
                            "Course": row['Course'],
                            "Section": row['Section'],
                            "Faculty": row['Faculty'],
                            "Week": w + 1,
                            "Day": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][d],
                            "Slot": f"Slot {s+1}",
                            "Room": f"CR-{i+1}"
                        })
    else:
        unscheduled = num_sections * 20

    return pd.DataFrame(schedule), unscheduled, status

schedule_df, unscheduled_count, solver_status = solve_timetable(sections_data, initial_rooms, reduced_rooms, reduction_week, max_daily_sessions_student)

# ==========================================
# 4. DEPENDENT VARIABLES & KPIs
# ==========================================
st.title("MBA Timetable Optimization Dashboard")
st.markdown("This dashboard uses **Google OR-Tools (CP-SAT)** to computationally resolve complex constraints including variable classroom availability, faculty clashes, and section splits to produce an conflict-free timetable.")

# Determine Capacities for Utilization Calc
total_capacity_slots = 0
for w in range(1, 11):
    cap = initial_rooms if w < reduction_week else reduced_rooms
    # Mon-Sat: 5 slots, Sun: 3 slots -> 33 slots per week per room
    total_capacity_slots += (cap * 33) 

total_sections = len(sections_data)
total_sessions_scheduled = len(schedule_df)
avg_utilization = (total_sessions_scheduled / total_capacity_slots * 100) if total_capacity_slots > 0 else 0

st.markdown("### 🏆 Key Performance Indicators")
col1, col2, col3, col4 = st.columns(4)
col1.metric("Total Active Sections", total_sections, delta=f"{total_sections - len(course_data)} splits", delta_color="inverse")
col2.metric("Total Sessions Scheduled", total_sessions_scheduled)
col3.metric("Overall Classroom Utilization", f"{avg_utilization:.1f}%")

if solver_status in [cp_model.OPTIMAL, cp_model.FEASIBLE]:
    col4.metric("Unscheduled/Conflicts", f"{unscheduled_count} Sessions", delta="Feasible Schedule ✅", delta_color="normal")
else:
    col4.metric("Unscheduled/Conflicts", "INFEASIBLE", delta="Try relaxing constraints ❌", delta_color="inverse")
    st.error("The solver could not find a feasible schedule with the current constraints. Please increase classrooms or max students per section.")
    st.stop()

st.markdown("---")

# ==========================================
# 5. VISUAL INSIGHTS (PLOTLY)
# ==========================================
st.markdown("### 📊 Visual Analytics & Insights")

c1, c2 = st.columns(2)

# Insight 1: Bar chart of Course Enrollments & Splits
with c1:
    fig1 = px.bar(course_data, x="Course", y="Students", color="Sections", 
                  title="Course Enrollments (Color indicates Splitting)",
                  color_continuous_scale=px.colors.sequential.Teal)
    fig1.add_hline(y=max_capacity, line_dash="dash", annotation_text="Max Capacity Limit", line_color="red")
    fig1.update_layout(plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)")
    st.plotly_chart(fig1, use_container_width=True)

# Insight 2: Line chart showing drop in classroom availability vs usage
with c2:
    weekly_usage = schedule_df.groupby('Week').size().reset_index(name='Used Sessions')
    
    # Calculate available capacity per week (slots * rooms)
    capacity_data = []
    for w in range(1, 11):
        cap = initial_rooms if w < reduction_week else reduced_rooms
        capacity_data.append({"Week": w, "Capacity Limit": cap * 33}) # 33 slots per week
    cap_df = pd.DataFrame(capacity_data)
    
    usage_vs_cap = pd.merge(weekly_usage, cap_df, on="Week", how="right").fillna(0)
    
    fig2 = go.Figure()
    fig2.add_trace(go.Scatter(x=usage_vs_cap['Week'], y=usage_vs_cap['Used Sessions'], mode='lines+markers', name='Actual Usage', line=dict(color='#1f77b4', width=3)))
    fig2.add_trace(go.Scatter(x=usage_vs_cap['Week'], y=usage_vs_cap['Capacity Limit'], mode='lines', name='Total Capacity', line=dict(color='#ff7f0e', width=2, dash='dash')))
    fig2.update_layout(title="Classroom Utilization vs Available Capacity Drop", xaxis_title="Week", yaxis_title="Total Sessions", plot_bgcolor="rgba(0,0,0,0)")
    fig2.add_vline(x=reduction_week - 0.5, line_width=1, line_dash="dash", line_color="red", annotation_text="Capacity Reduction")
    st.plotly_chart(fig2, use_container_width=True)


c3, c4 = st.columns(2)

# Insight 3: Histogram of Faculty Workload
with c3:
    faculty_workload = schedule_df.groupby('Faculty').size().reset_index(name='Total Sessions')
    fig3 = px.bar(faculty_workload.sort_values('Total Sessions', ascending=False), 
                  x="Faculty", y="Total Sessions", 
                  title="Faculty Workload Distribution (Over 10 Weeks)",
                  color="Total Sessions", color_continuous_scale="Blues")
    fig3.update_layout(plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)")
    st.plotly_chart(fig3, use_container_width=True)

# Insight 4: Pie chart of Morning vs Evening sessions
with c4:
    # Classify slots. 1 & 2 are Morning. 3 is Afternoon. 4 & 5 are Evening.
    def categorize_slot(slot):
        if slot in ['Slot 1', 'Slot 2']: return 'Morning (9:00 - 13:15)'
        elif slot == 'Slot 3': return 'Afternoon (13:15 - 14:45)'
        else: return 'Evening (15:00 - 19:45)'
        
    schedule_df['Time of Day'] = schedule_df['Slot'].apply(categorize_slot)
    time_usage = schedule_df.groupby('Time of Day').size().reset_index(name='Count')
    
    fig4 = px.pie(time_usage, names='Time of Day', values='Count', 
                  title="Distribution of Classes by Time of Day", hole=0.4,
                  color_discrete_sequence=px.colors.qualitative.Pastel)
    st.plotly_chart(fig4, use_container_width=True)


# Insight 5: Heatmap showing Classroom Utilization over 10 weeks
st.markdown("### 🗺️ Weekly Operational Heatmap")
heatmap_data = schedule_df.groupby(['Week', 'Day']).size().reset_index(name='Sessions')
# Ensure ordering of days
days_order = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
heatmap_pivot = heatmap_data.pivot(index='Day', columns='Week', values='Sessions').reindex(days_order).fillna(0)

fig5 = px.imshow(heatmap_pivot, text_auto=True, aspect="auto",
                 labels=dict(x="Week of Term", y="Day of Week", color="Sessions Scheduled"),
                 title="Session Density per Day across the Term", color_continuous_scale="YlGnBu")
st.plotly_chart(fig5, use_container_width=True)


# ==========================================
# 6. MASTER TIMETABLE DATA
# ==========================================
st.markdown("### 📋 Master Timetable Output")
st.caption("Complete mapping of Courses, Sections, Faculty, and Time/Room Allocations (Optimized constraint satisfaction).")
st.dataframe(schedule_df.sort_values(by=["Week", "Day", "Slot", "Room"]), use_container_width=True)
