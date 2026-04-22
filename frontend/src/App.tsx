/**
 * App Root Component
 *
 * Sets up React Router, global layout (Header + routes),
 * and manages the AddProject modal state.
 */

import { useState } from 'react';
import { BrowserRouter, Routes, Route } from 'react-router-dom';
import Header from './components/Header/Header';
import AddProjectModal from './components/AddProjectModal/AddProjectModal';
import Dashboard from './pages/Dashboard/Dashboard';
import ProjectDetail from './pages/ProjectDetail/ProjectDetail';
import Logs from './pages/Logs/Logs';
import AgentFlow from './pages/AgentFlow/AgentFlow';

export default function App() {
    const [showAddProject, setShowAddProject] = useState(false);
    const [refreshTrigger, setRefreshTrigger] = useState(0);

    const handleProjectAdded = () => {
        setRefreshTrigger(prev => prev + 1);
    };

    return (
        <BrowserRouter>
            <Header onAddProject={() => setShowAddProject(true)} />

            <main style={{ flex: 1 }}>
                <Routes>
                    <Route path="/" element={<Dashboard refreshTrigger={refreshTrigger} />} />
                    <Route path="/project/:id" element={<ProjectDetail />} />
                    <Route path="/logs" element={<Logs />} />
                    <Route path="/agent-flow" element={<AgentFlow />} />
                </Routes>
            </main>

            <AddProjectModal
                isOpen={showAddProject}
                onClose={() => setShowAddProject(false)}
                onProjectAdded={handleProjectAdded}
            />
        </BrowserRouter>
    );
}
