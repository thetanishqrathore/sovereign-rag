import React from 'react'

export default class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props)
    this.state = { error: null }
  }

  static getDerivedStateFromError(error) {
    return { error }
  }

  componentDidCatch(error, info) {
    console.error('app-render-error', error, info)
  }

  render() {
    if (this.state.error) {
      return (
        <div className="min-h-screen bg-app-bg text-text-primary flex items-center justify-center p-6">
          <div className="w-full max-w-md rounded-lg border border-border bg-card-bg p-6 shadow-xl">
            <h1 className="text-lg font-semibold">Something went wrong</h1>
            <p className="mt-2 text-sm text-text-muted">
              The interface hit a render error. Refresh the page to recover.
            </p>
            <button
              className="mt-5 rounded-md bg-accent px-4 py-2 text-sm font-medium text-white hover:opacity-90"
              onClick={() => window.location.reload()}
            >
              Refresh
            </button>
          </div>
        </div>
      )
    }

    return this.props.children
  }
}
